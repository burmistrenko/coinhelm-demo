from __future__ import annotations

import hashlib
import hmac
import json
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Protocol

from websockets.sync.client import connect
from .request_budget import budget_for


PRIVATE_TOPICS = ("order", "execution", "position")


class BybitStreamError(RuntimeError):
    """A private-stream protocol or authentication failure."""


class WebSocketConnection(Protocol):
    def __enter__(self) -> WebSocketConnection: ...

    def __exit__(self, *args: object) -> None: ...

    def send(self, message: str) -> None: ...

    def recv(self, timeout: float | None = None) -> str | bytes: ...


@dataclass(frozen=True)
class BybitPrivateEvent:
    topic: str
    data: tuple[dict[str, Any], ...]
    creation_time_ms: int | None


@dataclass(frozen=True)
class PrivateStreamAccount:
    connection_id: str
    websocket_url: str
    api_key: str = field(repr=False)
    api_secret: str = field(repr=False)


class BybitPrivateStream:
    """One authenticated Bybit private stream.

    The stream is deliberately an event signal, not the final persistence
    authority. CoinHelm performs its existing idempotent REST reconciliation
    after an event so reconnects, duplicates, and out-of-order messages cannot
    directly mutate trading state.
    """

    def __init__(
        self,
        *,
        websocket_url: str,
        api_key: str,
        api_secret: str,
        auth_window_ms: int,
        open_timeout_seconds: float,
        ping_interval_seconds: float = 20.0,
        topics: Iterable[str] = PRIVATE_TOPICS,
        connect_factory: Callable[..., WebSocketConnection] = connect,
        clock_ms: Callable[[], int] | None = None,
        monotonic: Callable[[], float] | None = None,
    ) -> None:
        self._websocket_url = websocket_url
        self._api_key = api_key
        self._api_secret = api_secret
        self._auth_window_ms = auth_window_ms
        self._open_timeout_seconds = open_timeout_seconds
        self._ping_interval_seconds = ping_interval_seconds
        self._topics = tuple(topics)
        self._connect = connect_factory
        self._request_budget = budget_for(connect_factory is connect)
        self._clock_ms = clock_ms or (lambda: int(time.time() * 1000))
        self._monotonic = monotonic or time.monotonic

    @staticmethod
    def _json(message: str | bytes) -> dict[str, Any]:
        try:
            raw = message.decode("utf-8") if isinstance(message, bytes) else message
            body = json.loads(raw)
        except (UnicodeDecodeError, ValueError, TypeError) as exc:
            raise BybitStreamError("Bybit private stream returned invalid JSON") from exc
        if not isinstance(body, dict):
            raise BybitStreamError("Bybit private stream returned an invalid message")
        return body

    def _authenticate(self, websocket: WebSocketConnection) -> None:
        expires = self._clock_ms() + self._auth_window_ms
        signature = hmac.new(
            self._api_secret.encode("utf-8"),
            f"GET/realtime{expires}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        websocket.send(json.dumps({
            "op": "auth",
            "args": [self._api_key, expires, signature],
        }, separators=(",", ":")))
        response = self._json(websocket.recv(timeout=self._open_timeout_seconds))
        if response.get("op") != "auth" or response.get("success") is not True:
            message = str(response.get("ret_msg") or response.get("retMsg") or "authentication failed")
            raise BybitStreamError(f"Bybit private stream authentication failed: {message}")

    def _subscribe(self, websocket: WebSocketConnection) -> None:
        websocket.send(json.dumps({
            "op": "subscribe", "args": list(self._topics),
        }, separators=(",", ":")))
        response = self._json(websocket.recv(timeout=self._open_timeout_seconds))
        if response.get("op") != "subscribe" or response.get("success") is not True:
            message = str(response.get("ret_msg") or response.get("retMsg") or "subscription failed")
            raise BybitStreamError(f"Bybit private stream subscription failed: {message}")

    def listen(
        self,
        on_event: Callable[[BybitPrivateEvent], None],
        stop_event: threading.Event,
        on_connected: Callable[[], None] | None = None,
    ) -> None:
        self._request_budget.before("BYBIT", "CONNECT", "/private-stream")
        with self._connect(
            self._websocket_url,
            open_timeout=self._open_timeout_seconds,
            close_timeout=self._open_timeout_seconds,
            ping_interval=None,
        ) as websocket:
            self._authenticate(websocket)
            self._subscribe(websocket)
            if on_connected:
                on_connected()
            next_ping = self._monotonic() + self._ping_interval_seconds
            while not stop_event.is_set():
                remaining = max(0.0, next_ping - self._monotonic())
                try:
                    message = websocket.recv(timeout=min(1.0, remaining))
                except TimeoutError:
                    message = None
                if message is not None:
                    body = self._json(message)
                    topic = str(body.get("topic") or "")
                    rows = body.get("data")
                    if topic in self._topics and isinstance(rows, list):
                        on_event(BybitPrivateEvent(
                            topic=topic,
                            data=tuple(row for row in rows if isinstance(row, dict)),
                            creation_time_ms=(
                                int(body["creationTime"])
                                if body.get("creationTime") not in (None, "")
                                else None
                            ),
                        ))
                if self._monotonic() >= next_ping:
                    websocket.send(json.dumps({"op": "ping"}, separators=(",", ":")))
                    next_ping = self._monotonic() + self._ping_interval_seconds


class BybitPrivateStreamSupervisor:
    """Maintain one reconnecting private stream per active exchange account."""

    def __init__(
        self,
        *,
        auth_window_ms: int,
        open_timeout_seconds: float,
        on_event: Callable[[str, BybitPrivateEvent], None],
        on_state: Callable[[str, bool, str | None], None] | None = None,
        reconnect_initial_seconds: float = 1.0,
        reconnect_max_seconds: float = 30.0,
        stream_factory: Callable[..., BybitPrivateStream] = BybitPrivateStream,
    ) -> None:
        self._auth_window_ms = auth_window_ms
        self._open_timeout_seconds = open_timeout_seconds
        self._on_event = on_event
        self._on_state = on_state or (lambda *_: None)
        self._reconnect_initial_seconds = reconnect_initial_seconds
        self._reconnect_max_seconds = reconnect_max_seconds
        self._stream_factory = stream_factory
        self._lock = threading.Lock()
        self._streams: dict[str, tuple[PrivateStreamAccount, threading.Event, threading.Thread]] = {}

    def sync(self, accounts: Iterable[PrivateStreamAccount]) -> None:
        desired = {account.connection_id: account for account in accounts}
        with self._lock:
            for connection_id, (current, stop_event, thread) in list(self._streams.items()):
                replacement = desired.get(connection_id)
                if replacement != current or not thread.is_alive():
                    stop_event.set()
                    self._streams.pop(connection_id, None)
            for connection_id, account in desired.items():
                if connection_id in self._streams:
                    continue
                stop_event = threading.Event()
                thread = threading.Thread(
                    target=self._run,
                    args=(account, stop_event),
                    name=f"bybit-private-{connection_id[:8]}",
                    daemon=True,
                )
                self._streams[connection_id] = (account, stop_event, thread)
                thread.start()

    def close(self) -> None:
        with self._lock:
            streams = list(self._streams.values())
            self._streams.clear()
        for _, stop_event, _ in streams:
            stop_event.set()
        for _, _, thread in streams:
            thread.join(timeout=self._open_timeout_seconds + 1.0)

    def active_connection_ids(self) -> set[str]:
        with self._lock:
            return {
                connection_id for connection_id, (_, _, thread) in self._streams.items()
                if thread.is_alive()
            }

    def _run(self, account: PrivateStreamAccount, stop_event: threading.Event) -> None:
        delay = self._reconnect_initial_seconds
        while not stop_event.is_set():
            try:
                stream = self._stream_factory(
                    websocket_url=account.websocket_url,
                    api_key=account.api_key,
                    api_secret=account.api_secret,
                    auth_window_ms=self._auth_window_ms,
                    open_timeout_seconds=self._open_timeout_seconds,
                )
                stream.listen(
                    lambda event: self._on_event(account.connection_id, event),
                    stop_event,
                    on_connected=lambda: self._on_state(account.connection_id, True, None),
                )
                delay = self._reconnect_initial_seconds
            except Exception as exc:
                self._on_state(account.connection_id, False, str(exc))
            if stop_event.wait(delay):
                break
            delay = min(delay * 2, self._reconnect_max_seconds)
        self._on_state(account.connection_id, False, None)
