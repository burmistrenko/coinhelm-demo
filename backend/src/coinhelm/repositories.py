from __future__ import annotations

import uuid
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

from psycopg.types.json import Jsonb

from .database import Database
from .grid_flexible_policy import apply_flexible_policy
from .models import GridAutomationSettings


class UserRepository:
    def __init__(self, database: Database):
        self.database = database

    def by_email(self, email: str) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            return connection.execute(
                "SELECT * FROM users WHERE email = %s",
                (email.strip().lower(),),
            ).fetchone()

    def by_id(self, user_id: str) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            return connection.execute(
                "SELECT * FROM users WHERE id = %s",
                (user_id,),
            ).fetchone()

    def create(self, email: str, password_hash: str, *, role: str = "user") -> dict[str, Any]:
        user_id = str(uuid.uuid4())
        with self.database.connect() as connection:
            user = connection.execute(
                """
                INSERT INTO users (id, email, password_hash, role)
                VALUES (%s, %s, %s, %s)
                RETURNING *
                """,
                (user_id, email.strip().lower(), password_hash, role),
            ).fetchone()
            connection.execute(
                "INSERT INTO user_preferences (user_id, theme) VALUES (%s, %s)",
                (user_id, "crypto-man"),
            )
            return user

    def list(self, *, search: str, page: int, page_size: int) -> tuple[list[dict[str, Any]], int]:
        pattern = f"%{search.strip().lower()}%"
        offset = (page - 1) * page_size
        with self.database.connect() as connection:
            total = connection.execute(
                "SELECT count(*) AS count FROM users WHERE email ILIKE %s",
                (pattern,),
            ).fetchone()["count"]
            rows = connection.execute(
                """
                SELECT id, email, created_at
                FROM users
                WHERE email ILIKE %s
                ORDER BY created_at DESC
                LIMIT %s OFFSET %s
                """,
                (pattern, page_size, offset),
            ).fetchall()
        return list(rows), int(total)

    def update_password(self, user_id: str, password_hash: str) -> None:
        with self.database.connect() as connection:
            connection.execute(
                """
                UPDATE users
                SET password_hash = %s, auth_version = auth_version + 1, updated_at = now()
                WHERE id = %s
                """,
                (password_hash, user_id),
            )

    def replace_password_hash(self, user_id: str, password_hash: str) -> None:
        with self.database.connect() as connection:
            connection.execute(
                "UPDATE users SET password_hash = %s, updated_at = now() WHERE id = %s",
                (password_hash, user_id),
            )


class RefreshSessionRepository:
    def __init__(self, database: Database):
        self.database = database

    def create(
        self,
        user_id: str,
        token_hash: bytes,
        auth_version: int,
        expires_at: datetime,
    ) -> dict[str, Any]:
        session_id = str(uuid.uuid4())
        with self.database.connect() as connection:
            return connection.execute(
                """
                INSERT INTO refresh_sessions (
                    id, user_id, token_hash, auth_version, expires_at
                ) VALUES (%s, %s, %s, %s, %s)
                RETURNING *
                """,
                (session_id, user_id, token_hash, auth_version, expires_at),
            ).fetchone()

    def active_for_token(self, token_hash: bytes) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            return connection.execute(
                """
                SELECT *
                FROM refresh_sessions
                WHERE token_hash = %s
                  AND revoked_at IS NULL
                  AND expires_at > now()
                """,
                (token_hash,),
            ).fetchone()

    def rotate(
        self,
        session_id: str,
        expected_token_hash: bytes,
        new_token_hash: bytes,
        expires_at: datetime,
    ) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            return connection.execute(
                """
                UPDATE refresh_sessions
                SET token_hash = %s, expires_at = %s, last_used_at = now()
                WHERE id = %s
                  AND token_hash = %s
                  AND revoked_at IS NULL
                  AND expires_at > now()
                RETURNING *
                """,
                (new_token_hash, expires_at, session_id, expected_token_hash),
            ).fetchone()

    def revoke_token(self, token_hash: bytes) -> None:
        with self.database.connect() as connection:
            connection.execute(
                """
                UPDATE refresh_sessions
                SET revoked_at = COALESCE(revoked_at, now())
                WHERE token_hash = %s
                """,
                (token_hash,),
            )

    def revoke_user(self, user_id: str) -> None:
        with self.database.connect() as connection:
            connection.execute(
                """
                UPDATE refresh_sessions
                SET revoked_at = COALESCE(revoked_at, now())
                WHERE user_id = %s AND revoked_at IS NULL
                """,
                (user_id,),
            )


class LoginAttemptRepository:
    def __init__(self, database: Database):
        self.database = database

    def recent_failures(self, email: str, *, window_minutes: int = 15) -> int:
        since = datetime.now(timezone.utc) - timedelta(minutes=window_minutes)
        with self.database.connect() as connection:
            row = connection.execute(
                """
                SELECT count(*) AS count
                FROM login_attempts
                WHERE email = %s AND success = false AND attempted_at >= %s
                """,
                (email.strip().lower(), since),
            ).fetchone()
        return int(row["count"])

    def record(self, email: str, success: bool, ip_address: str) -> None:
        with self.database.connect() as connection:
            connection.execute(
                "INSERT INTO login_attempts (email, success, ip_address) VALUES (%s, %s, %s)",
                (email.strip().lower(), success, ip_address or None),
            )


class ProfileRepository:
    selected_account_id: str | None = None

    def __init__(self, database: Database):
        self.database = database

    def preference(self, user_id: str) -> dict[str, Any]:
        with self.database.connect() as connection:
            return connection.execute(
                "SELECT theme FROM user_preferences WHERE user_id = %s",
                (user_id,),
            ).fetchone()

    def update_preference(self, user_id: str, theme: str) -> dict[str, Any]:
        with self.database.connect() as connection:
            return connection.execute(
                """
                INSERT INTO user_preferences (user_id, theme) VALUES (%s, %s)
                ON CONFLICT (user_id) DO UPDATE
                SET theme = EXCLUDED.theme, updated_at = now()
                RETURNING theme
                """,
                (user_id, theme),
            ).fetchone()

    def exchange_connections(self, user_id: str) -> list[dict[str, Any]]:
        with self.database.connect() as connection:
            return list(connection.execute(
                "SELECT * FROM exchange_connections WHERE user_id = %s ORDER BY created_at, title",
                (user_id,),
            ).fetchall())

    def exchange_connection(self, user_id: str, connection_id: str | None = None) -> dict[str, Any] | None:
        connection_id = connection_id or self.selected_account_id
        with self.database.connect() as connection:
            if connection_id:
                return connection.execute(
                    "SELECT * FROM exchange_connections WHERE user_id = %s AND id = %s",
                    (user_id, connection_id),
                ).fetchone()
            return connection.execute(
                "SELECT * FROM exchange_connections WHERE user_id = %s ORDER BY created_at LIMIT 1",
                (user_id,),
            ).fetchone()

    def update_exchange_theme(self, user_id: str, account_id: str, theme: str) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            return connection.execute(
                "UPDATE exchange_connections SET theme = %s WHERE user_id = %s AND id = %s RETURNING theme",
                (theme, user_id, account_id),
            ).fetchone()

    def selected_exchange_connection(self, user_id: str, module: str) -> dict[str, Any] | None:
        if self.selected_account_id:
            return self.exchange_connection(user_id, self.selected_account_id)
        with self.database.connect() as connection:
            return connection.execute(
                """
                SELECT account.*
                FROM module_exchange_accounts AS selected
                JOIN exchange_connections AS account ON account.id = selected.exchange_connection_id
                WHERE selected.user_id = %s AND selected.module = %s
                """,
                (user_id, module),
            ).fetchone()

    def module_exchange_accounts(self, user_id: str) -> dict[str, str]:
        with self.database.connect() as connection:
            rows = connection.execute(
                "SELECT module, exchange_connection_id FROM module_exchange_accounts WHERE user_id = %s",
                (user_id,),
            ).fetchall()
        return {row["module"]: str(row["exchange_connection_id"]) for row in rows}

    def select_exchange_connection(self, user_id: str, module: str, connection_id: str) -> None:
        other = "CALCULATOR" if module == "GRID" else "GRID"
        with self.database.connect() as connection:
            owned = connection.execute(
                "SELECT id FROM exchange_connections WHERE id = %s AND user_id = %s AND verification_status = 'ok'",
                (connection_id, user_id),
            ).fetchone()
            if not owned:
                raise ValueError("Select a verified exchange account from your profile.")
            collision = connection.execute(
                "SELECT module FROM module_exchange_accounts WHERE exchange_connection_id = %s AND module = %s",
                (connection_id, other),
            ).fetchone()
            if collision:
                raise ValueError(
                    "This account is already selected in the Grid module." if other == "GRID"
                    else "This account is already selected in the Calculator."
                )
            connection.execute(
                """
                INSERT INTO module_exchange_accounts (user_id, module, exchange_connection_id)
                VALUES (%s, %s, %s)
                ON CONFLICT (user_id, module) DO UPDATE SET
                    exchange_connection_id = EXCLUDED.exchange_connection_id,
                    updated_at = now()
                """,
                (user_id, module, connection_id),
            )

    def clear_exchange_connection_selection(self, user_id: str, module: str) -> None:
        with self.database.connect() as connection:
            connection.execute(
                "DELETE FROM module_exchange_accounts WHERE user_id = %s AND module = %s",
                (user_id, module),
            )

    def save_exchange_connection(
        self, user_id: str, values: dict[str, Any], connection_id: str | None = None,
    ) -> str:
        target_id = connection_id or str(uuid.uuid4())
        with self.database.connect() as connection:
            if connection_id:
                updated = connection.execute(
                    """
                    UPDATE exchange_connections SET
                        title = %s, exchange = %s, trading_mode = %s,
                        api_key_ciphertext = %s, api_secret_ciphertext = %s,
                        margin_mode = %s, live_trading_enabled = %s,
                        verified_at = now(), verification_status = 'ok', updated_at = now()
                    WHERE id = %s AND user_id = %s
                    RETURNING id
                    """,
                    (
                        values["title"], values["exchange"], values["trading_mode"],
                        values["api_key_ciphertext"], values["api_secret_ciphertext"],
                        values.get("margin_mode"),
                        values.get("live_trading_enabled", False),
                        connection_id, user_id,
                    ),
                ).fetchone()
                if not updated:
                    raise ValueError("Exchange account not found.")
                return str(updated["id"])
            connection.execute(
                """
                INSERT INTO exchange_connections (
                    id, user_id, title, exchange, trading_mode,
                    api_key_ciphertext, api_secret_ciphertext, margin_mode,
                    live_trading_enabled, verified_at, verification_status
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, now(), 'ok')
                """,
                (
                    target_id, user_id, values["title"],
                    values["exchange"],
                    values["trading_mode"],
                    values["api_key_ciphertext"], values["api_secret_ciphertext"],
                    values.get("margin_mode"),
                    values.get("live_trading_enabled", False),
                ),
            )
        return target_id

    def set_live_trading_enabled(
        self, user_id: str, connection_id: str, enabled: bool,
    ) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            return connection.execute(
                """
                UPDATE exchange_connections
                SET live_trading_enabled = %s, updated_at = now()
                WHERE id = %s AND user_id = %s
                  AND trading_mode = 'LIVE' AND verification_status = 'ok'
                RETURNING *
                """,
                (enabled, connection_id, user_id),
            ).fetchone()

    def confirm_exchange_verification(self, row: dict[str, Any]) -> bool:
        with self.database.connect() as connection:
            result = connection.execute(
                """
                UPDATE exchange_connections
                SET verified_at = now(), verification_status = 'ok', updated_at = now()
                WHERE id = %s AND user_id = %s AND exchange = %s AND trading_mode = %s
                  AND api_key_ciphertext = %s AND api_secret_ciphertext = %s
                  AND verified_at IS NOT DISTINCT FROM %s
                  AND verification_status IS NOT DISTINCT FROM %s
                """,
                (row["id"], row["user_id"], row["exchange"], row["trading_mode"],
                 row["api_key_ciphertext"], row["api_secret_ciphertext"],
                 row["verified_at"], row["verification_status"]),
            )
            return result.rowcount == 1

    def mark_exchange_verification(self, user_id: str, status: str, connection_id: str | None = None) -> None:
        with self.database.connect() as connection:
            connection.execute(
                """
                UPDATE exchange_connections
                SET verified_at = now(), verification_status = %s, updated_at = now()
                WHERE user_id = %s AND (%s::uuid IS NULL OR id = %s::uuid)
                """,
                (status, user_id, connection_id, connection_id),
            )

    def openai_connection(self, user_id: str) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            return connection.execute(
                "SELECT * FROM openai_connections WHERE user_id = %s",
                (user_id,),
            ).fetchone()

    def save_openai_connection(self, user_id: str, values: dict[str, Any]) -> None:
        with self.database.connect() as connection:
            connection.execute(
                """
                INSERT INTO openai_connections (
                    user_id, base_url, api_key_ciphertext, model_id,
                    decision_timeout_sec, max_output_tokens, reasoning_effort
                ) VALUES (%s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (user_id) DO UPDATE SET
                    base_url = EXCLUDED.base_url,
                    api_key_ciphertext = COALESCE(EXCLUDED.api_key_ciphertext, openai_connections.api_key_ciphertext),
                    model_id = EXCLUDED.model_id,
                    decision_timeout_sec = EXCLUDED.decision_timeout_sec,
                    max_output_tokens = EXCLUDED.max_output_tokens,
                    reasoning_effort = EXCLUDED.reasoning_effort,
                    verified_at = NULL,
                    verification_status = NULL,
                    updated_at = now()
                """,
                (
                    user_id,
                    values["base_url"],
                    values.get("api_key_ciphertext"),
                    values["model_id"],
                    values.get("decision_timeout_sec"),
                    values.get("max_output_tokens"),
                    values.get("reasoning_effort"),
                ),
            )


class MarketAnalysisRepository:
    def __init__(self, database: Database):
        self.database = database

    def create(self, user_id: str, values: dict[str, Any]) -> dict[str, Any]:
        analysis_id = str(uuid.uuid4())
        with self.database.connect() as connection:
            return connection.execute(
                """
                INSERT INTO market_analyses (
                    id, user_id, kind, title, period, exchange, symbols,
                    content, sources, model_id, facts, prompt, ai_error, metadata
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING *
                """,
                (
                    analysis_id, user_id, values["kind"], values["title"],
                    values["period"], values["exchange"], values["symbols"],
                    values["content"], Jsonb(values.get("sources") or []), values["model_id"],
                    Jsonb(values.get("facts") or []), values.get("prompt"), values.get("ai_error"),
                    Jsonb(values.get("metadata") or {}),
                ),
            ).fetchone()

    def list(self, user_id: str, limit: int) -> list[dict[str, Any]]:
        with self.database.connect() as connection:
            return list(connection.execute(
                """
                SELECT * FROM market_analyses
                WHERE user_id = %s
                ORDER BY created_at DESC
                LIMIT %s
                """,
                (user_id, limit),
            ).fetchall())


class CalculatorOrderRepository:
    """Idempotency and audit record for explicit Calculator submissions."""

    def __init__(self, database: Database):
        self.database = database

    def completed_for_account(self, user_id: str, account_id: str) -> list[dict[str, Any]]:
        with self.database.connect() as connection:
            return list(connection.execute(
                """
                SELECT id, symbol, direction, order_kind, status, created_at, completed_at,
                       exchange_order_id, final_close_order_id, filled_quantity, active_entry_price,
                       take_profit_price, active_stop_loss_price, input_payload, quote_payload, error_text
                FROM calculator_orders
                WHERE user_id = %s AND exchange_connection_id = %s
                  AND status IN ('COMPLETED_TP', 'COMPLETED_SL', 'COMPLETED_MANUAL',
                                 'CLOSED_EXTERNALLY', 'ENTRY_CANCELLED')
                ORDER BY COALESCE(completed_at, updated_at) DESC, id DESC
                """,
                (user_id, account_id),
            ).fetchall())

    def by_id(self, user_id: str, order_id: str) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            return connection.execute(
                "SELECT * FROM calculator_orders WHERE id = %s AND user_id = %s",
                (order_id, user_id),
            ).fetchone()

    def latest_for_symbol(
        self, user_id: str, exchange_connection_id: str, symbol: str,
    ) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            return connection.execute(
                """
                SELECT * FROM calculator_orders
                WHERE user_id = %s AND exchange_connection_id = %s AND symbol = %s
                ORDER BY created_at DESC
                LIMIT 1
                """,
                (user_id, exchange_connection_id, symbol),
            ).fetchone()

    def active_for_exchange_connection(
        self, user_id: str, exchange_connection_id: str,
    ) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            return connection.execute(
                """
                SELECT * FROM calculator_orders
                WHERE user_id = %s AND exchange_connection_id = %s
                  AND status IN (
                    'SUBMITTING', 'ENTRY_OPEN', 'ACTIVE', 'CLOSING_MANUAL', 'NEEDS_ATTENTION'
                  )
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (user_id, exchange_connection_id),
            ).fetchone()

    def managed_orders_for_exchange_connection(
        self, user_id: str, exchange_connection_id: str,
    ) -> list[dict[str, Any]]:
        with self.database.connect() as connection:
            return list(connection.execute(
                """
                SELECT id, symbol, exchange_order_id, take_profit_exchange_order_id, status
                FROM calculator_orders
                WHERE user_id = %s AND exchange_connection_id = %s
                  AND status IN (
                    'SUBMITTING', 'ENTRY_OPEN', 'ACTIVE', 'CLOSING_MANUAL', 'NEEDS_ATTENTION'
                  )
                ORDER BY updated_at DESC
                """,
                (user_id, exchange_connection_id),
            ).fetchall())

    def managed_orders_by_exchange_order_ids(self, order_ids: set[str], *, user_id: str, exchange_connection_id: str) -> list[dict[str, Any]]:
        if not order_ids:
            return []
        with self.database.connect() as connection:
            return list(connection.execute(
                """
                SELECT id, symbol, exchange_order_id, take_profit_exchange_order_id, status
                FROM calculator_orders
                WHERE status IN (
                  'SUBMITTING', 'ENTRY_OPEN', 'ACTIVE', 'CLOSING_MANUAL', 'NEEDS_ATTENTION'
                )
                  AND (
                    exchange_order_id = ANY(%s)
                    OR take_profit_exchange_order_id = ANY(%s)
                  )
                  AND user_id = %s AND exchange_connection_id = %s
                ORDER BY updated_at DESC
                """,
                (list(order_ids), list(order_ids), user_id, exchange_connection_id),
            ).fetchall())

    def closed_order_ids_for_exchange_connection(
        self, user_id: str, exchange_connection_id: str,
    ) -> set[str]:
        with self.database.connect() as connection:
            rows = connection.execute(
                """
                SELECT final_close_order_id
                FROM calculator_orders
                WHERE user_id = %s AND exchange_connection_id = %s
                  AND final_close_order_id IS NOT NULL
                """,
                (user_id, exchange_connection_id),
            ).fetchall()
        return {str(row["final_close_order_id"]) for row in rows}

    def begin(self, user_id: str, order_id: str, values: dict[str, Any]) -> dict[str, Any]:
        with self.database.connect() as connection:
            account_id = values.get('exchange_connection_id')
            if account_id:
                connection.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (str(account_id),))
                occupied = connection.execute(
                    """SELECT 1 FROM grid_run_symbols s JOIN grid_runs r ON r.id=s.run_id
                    WHERE r.user_id=%s AND r.exchange_connection_id=%s AND s.symbol=%s
                      AND r.status IN ('STARTING','RUNNING','STOPPING')
                      AND s.status NOT IN ('STOPPED','STOPPED_BY_SL','ERROR') LIMIT 1""",
                    (user_id,account_id,values['symbol']),
                ).fetchone()
                if occupied:
                    raise ValueError(values['symbol'] + ' is already used by Grid.')
                neutral = connection.execute(
                    """SELECT 1 FROM neutral_grid_runs
                    WHERE exchange_connection_id=%s AND symbol=%s AND status<>'STOPPED'""",
                    (account_id, values['symbol']),
                ).fetchone()
                if neutral:
                    raise ValueError(f"The {values['symbol']} pair is occupied by the Neutral Grid.")
            created = connection.execute(
                """
                INSERT INTO calculator_orders (
                    id, user_id, exchange, trading_mode, symbol, direction,
                    order_kind, order_link_id, status, input_payload, quote_payload,
                    exchange_connection_id
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'SUBMITTING', %s, %s, %s)
                ON CONFLICT (id) DO NOTHING
                RETURNING *
                """,
                (
                    order_id, user_id, values["exchange"], values["trading_mode"],
                    values["symbol"], values["direction"], values["order_kind"],
                    values["order_link_id"], Jsonb(values["inputs"]), Jsonb(values["quote"]),
                    values.get("exchange_connection_id"),
                ),
            ).fetchone()
            if created:
                return {**created, "created_now": True}
            existing = connection.execute(
                "SELECT * FROM calculator_orders WHERE id = %s AND user_id = %s",
                (order_id, user_id),
            ).fetchone()
            if not existing:
                raise ValueError("Submission ID is already in use")
            return {**existing, "created_now": False}

    def mark_submitted(self, user_id: str, order_id: str, exchange_order_id: str) -> dict[str, Any]:
        with self.database.connect() as connection:
            return connection.execute(
                """
                UPDATE calculator_orders
                SET status = 'ENTRY_OPEN', exchange_order_id = %s,
                    error_text = NULL, updated_at = now()
                WHERE id = %s AND user_id = %s
                RETURNING *
                """,
                (exchange_order_id, order_id, user_id),
            ).fetchone()

    def mark_needs_attention(self, user_id: str, order_id: str, message: str) -> dict[str, Any]:
        with self.database.connect() as connection:
            return connection.execute(
                """
                UPDATE calculator_orders
                SET status = 'NEEDS_ATTENTION', error_text = %s, updated_at = now()
                WHERE id = %s AND user_id = %s
                RETURNING *
                """,
                (message, order_id, user_id),
            ).fetchone()

    def mark_entry_cancelled(
        self, user_id: str, order_id: str, message: str,
    ) -> dict[str, Any]:
        with self.database.connect() as connection:
            return connection.execute(
                """
                UPDATE calculator_orders
                SET status = 'ENTRY_CANCELLED', error_text = %s,
                    completed_at = COALESCE(completed_at, now()), updated_at = now()
                WHERE id = %s AND user_id = %s
                RETURNING *
                """,
                (message, order_id, user_id),
            ).fetchone()

    def active_for_symbol(
        self, user_id: str, exchange_connection_id: str, symbol: str,
    ) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            return connection.execute(
                """
                SELECT * FROM calculator_orders
                WHERE user_id = %s AND exchange_connection_id = %s AND symbol = %s
                  AND status IN ('ENTRY_OPEN', 'ACTIVE', 'CLOSING_MANUAL', 'NEEDS_ATTENTION')
                ORDER BY updated_at DESC
                LIMIT 1
                """,
                (user_id, exchange_connection_id, symbol),
            ).fetchone()

    def request_manual_close(
        self, user_id: str, order_id: str, exchange_connection_id: str,
    ) -> tuple[dict[str, Any], int]:
        """Atomically mark one owned Calculator position closing and enqueue its worker command."""
        with self.database.connect() as connection:
            connection.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',(str(order_id),))
            partial=connection.execute("SELECT 1 FROM position_partial_closes WHERE exchange_connection_id=%s AND owner_id=%s AND status IN ('PREPARING','SUBMITTING','UNCERTAIN','OPEN','CANCELLING') LIMIT 1",(exchange_connection_id,order_id)).fetchone()
            if partial:
                raise ValueError('First cancel the remainder of the active partial close.')
            row = connection.execute(
                """
                SELECT * FROM calculator_orders
                WHERE id = %s AND user_id = %s AND exchange_connection_id = %s
                FOR UPDATE
                """,
                (order_id, user_id, exchange_connection_id),
            ).fetchone()
            if not row:
                raise ValueError("Calculator position not found.")
            if row["status"] not in {"ENTRY_OPEN", "ACTIVE", "CLOSING_MANUAL", "NEEDS_ATTENTION"}:
                raise ValueError("This Calculator position has already completed.")
            if row["status"] == "CLOSING_MANUAL":
                existing = connection.execute(
                    """
                    SELECT id FROM grid_commands
                    WHERE user_id = %s AND calculator_order_id = %s
                      AND command = 'CLOSE_CALCULATOR_POSITION'
                      AND status IN ('PENDING', 'PROCESSING')
                    ORDER BY id DESC LIMIT 1
                    """,
                    (user_id, order_id),
                ).fetchone()
                if existing:
                    return row, int(existing["id"])
            link = str(row.get("manual_close_order_link_id") or "")
            if not link:
                compact_id = str(order_id).replace("-", "")[:27]
                link = f"chcm{compact_id}"[:36]
            updated = connection.execute(
                """
                UPDATE calculator_orders
                SET status = 'CLOSING_MANUAL', manual_close_order_link_id = %s,
                    manual_close_requested_at = COALESCE(manual_close_requested_at, now()),
                    error_text = NULL, updated_at = now()
                WHERE id = %s AND user_id = %s
                RETURNING *
                """,
                (link, order_id, user_id),
            ).fetchone()
            command = connection.execute(
                """
                INSERT INTO grid_commands (
                    user_id, run_id, command, symbol, exchange_connection_id,
                    calculator_order_id
                ) VALUES (%s, NULL, 'CLOSE_CALCULATOR_POSITION', %s, %s, %s)
                RETURNING id
                """,
                (user_id, updated["symbol"], exchange_connection_id, order_id),
            ).fetchone()
        return updated, int(command["id"])


class GridSymbolAlreadyActiveError(RuntimeError):
    pass


class ProtectionRequestConflict(ValueError):
    """the identity is already bound to a different TP/SL change or scope."""


class GridRepository:
    """Purpose-specific persistence shared by the API and the Grid worker."""

    def __init__(self, database: Database):
        self.database = database

    def partial_closes_for_account(self, user_id: str, account_id: str, order_ids: set[str]) -> list[dict]:
        if not order_ids:
            return []
        with self.database.connect() as connection:
            return list(connection.execute("""SELECT p.*,n.plan->>'gridType' AS grid_type
                FROM position_partial_closes p LEFT JOIN neutral_grid_runs n
                ON p.owner_kind='SIGNED' AND n.id=p.owner_id
                WHERE p.user_id=%s AND p.exchange_connection_id=%s AND p.exchange_order_id=ANY(%s)""",
                (user_id,account_id,list(order_ids))).fetchall())

    def config(self, user_id: str, account_id: str | None = None) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        config_table = "grid_account_configs" if account_id else "grid_configs"
        symbol_table = "grid_account_config_symbols" if account_id else "grid_config_symbols"
        where = "user_id = %s AND exchange_connection_id = %s" if account_id else "user_id = %s"
        params = (user_id, account_id) if account_id else (user_id,)
        with self.database.connect() as connection:
            config = connection.execute(f"SELECT * FROM {config_table} WHERE {where}", params).fetchone()
            symbols = connection.execute(
                f"SELECT symbol, enabled, investment_usdt, stop_loss_pct, sell_strategy, entry_price FROM {symbol_table} WHERE {where} ORDER BY display_order",
                params,
            ).fetchall()
        return config, list(symbols)

    def worker_online(self, max_age_seconds: int = 10) -> bool:
        with self.database.connect() as connection:
            row = connection.execute(
                """
                SELECT seen_at > now() - make_interval(secs => %s) AS online
                FROM grid_worker_heartbeat WHERE singleton = true
                """,
                (max_age_seconds,),
            ).fetchone()
        return bool(row and row["online"])

    def save_config(self, user_id: str, config: dict[str, Any], symbols: list[dict[str, Any]], account_id: str | None = None) -> None:
        config_table = "grid_account_configs" if account_id else "grid_configs"
        symbol_table = "grid_account_config_symbols" if account_id else "grid_config_symbols"
        account_column = ", exchange_connection_id" if account_id else ""
        account_value = ", %s" if account_id else ""
        conflict = "user_id, exchange_connection_id" if account_id else "user_id"
        where = "user_id = %s AND exchange_connection_id = %s" if account_id else "user_id = %s"
        with self.database.connect() as connection:
            if account_id:
                connection.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (account_id,))
            connection.execute(
                f"""
                INSERT INTO {config_table} (
                    user_id{account_column}, investment_mode, shared_investment_usdt, leverage,
                    grid_count, range_mode, range_pct, min_net_profit_usdt,
                    take_profit_buffer_pct, stop_loss_enabled, stop_loss_mode,
                    stop_loss_pct, demo_maker_fee_pct, demo_taker_fee_pct,
                    session_profit_protection_enabled,
                    session_profit_activation_risk_pct,
                    session_profit_retain_peak_pct,
                    session_profit_max_giveback_risk_pct,
                    session_enough_profit_usdt
                ) VALUES (
                    %s{account_value}, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, %s, %s, %s, %s, %s
                )
                ON CONFLICT ({conflict}) DO UPDATE SET
                    investment_mode = EXCLUDED.investment_mode,
                    shared_investment_usdt = EXCLUDED.shared_investment_usdt,
                    leverage = EXCLUDED.leverage,
                    grid_count = EXCLUDED.grid_count,
                    range_mode = EXCLUDED.range_mode,
                    range_pct = EXCLUDED.range_pct,
                    min_net_profit_usdt = EXCLUDED.min_net_profit_usdt,
                    take_profit_buffer_pct = EXCLUDED.take_profit_buffer_pct,
                    stop_loss_enabled = EXCLUDED.stop_loss_enabled,
                    stop_loss_mode = EXCLUDED.stop_loss_mode,
                    stop_loss_pct = EXCLUDED.stop_loss_pct,
                    demo_maker_fee_pct = EXCLUDED.demo_maker_fee_pct,
                    demo_taker_fee_pct = EXCLUDED.demo_taker_fee_pct,
                    session_profit_protection_enabled = EXCLUDED.session_profit_protection_enabled,
                    session_profit_activation_risk_pct = EXCLUDED.session_profit_activation_risk_pct,
                    session_profit_retain_peak_pct = EXCLUDED.session_profit_retain_peak_pct,
                    session_profit_max_giveback_risk_pct = EXCLUDED.session_profit_max_giveback_risk_pct,
                    session_enough_profit_usdt = EXCLUDED.session_enough_profit_usdt,
                    updated_at = now()
                """,
                (
                    user_id, *((account_id,) if account_id else ()), config["investment_mode"], config["shared_investment_usdt"], config["leverage"],
                    config["grid_count"], config["range_mode"], config.get("range_pct"),
                    config["min_net_profit_usdt"], config["take_profit_buffer_pct"],
                    config["stop_loss_enabled"], config["stop_loss_mode"], config.get("stop_loss_pct"),
                    config.get("demo_maker_fee_pct"), config.get("demo_taker_fee_pct"),
                    config["session_profit_protection_enabled"],
                    config["session_profit_activation_risk_pct"],
                    config["session_profit_retain_peak_pct"],
                    config["session_profit_max_giveback_risk_pct"],
                    config.get("session_enough_profit_usdt"),
                ),
            )
            connection.execute(f"UPDATE {config_table} SET max_cycles = %s WHERE {where}",
                               (config.get("max_cycles"), user_id, account_id) if account_id else (config.get("max_cycles"), user_id))
            connection.execute(f"UPDATE {config_table} SET geometry_parameters = %s WHERE {where}",
                               (Jsonb(config["geometry_parameters"]) if config.get("geometry_parameters") else None,
                                user_id, *((account_id,) if account_id else ())))
            connection.execute(f"UPDATE {config_table} SET buy_streak_limit=%s WHERE {where}",
                               (config.get("buy_streak_limit"), user_id, *((account_id,) if account_id else ())))
            connection.execute(f"UPDATE {config_table} SET auto_margin_enabled=%s WHERE {where}",
                               (config.get("auto_margin_enabled", False), user_id, *((account_id,) if account_id else ())))
            if "automation_controls" in config:
                connection.execute(f"UPDATE {config_table} SET automation_controls=%s WHERE {where}",
                                   (Jsonb(config["automation_controls"]), user_id, *((account_id,) if account_id else ())))
            connection.execute(f"UPDATE {config_table} SET downside_protection_enabled=%s, downside_profit_buffer_pct=%s WHERE {where}",
                               (config.get("downside_protection_enabled", False), config.get("downside_profit_buffer_pct", 0),
                                user_id, *((account_id,) if account_id else ())))
            connection.execute(f"DELETE FROM {symbol_table} WHERE {where}", (user_id, account_id) if account_id else (user_id,))
            for index, row in enumerate(symbols):
                connection.execute(
                    f"""
                    INSERT INTO {symbol_table} (
                        user_id{account_column}, symbol, display_order, enabled, investment_usdt, stop_loss_pct, sell_strategy, entry_price
                    ) VALUES (%s{account_value}, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (user_id, *((account_id,) if account_id else ()), row["symbol"], index, row["enabled"], row["investment_usdt"], row.get("stop_loss_pct"), row.get("sell_strategy", "POSITION_AVERAGE"), row.get("entry_price")),
                )

    def active_run(self, user_id: str, exchange_connection_id: str | None = None) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            return connection.execute(
                """
                SELECT * FROM grid_runs
                WHERE user_id = %s AND status IN ('STARTING', 'RUNNING', 'STOPPING')
                  AND (%s::uuid IS NULL OR exchange_connection_id = %s::uuid)
                  AND (%s::uuid IS NOT NULL OR (SELECT count(*) FROM grid_runs all_runs
                       WHERE all_runs.user_id = %s
                         AND all_runs.status IN ('STARTING', 'RUNNING', 'STOPPING')) = 1)
                ORDER BY started_at DESC LIMIT 1
                """,
                (user_id, exchange_connection_id, exchange_connection_id, exchange_connection_id, user_id),
            ).fetchone()

    def active_symbol(
        self, user_id: str, symbol: str, exchange_connection_id: str | None = None,
    ) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            return connection.execute(
                """
                SELECT s.*, c.session_profit_protection_enabled
                FROM grid_run_symbols s
                JOIN grid_runs r ON r.id = s.run_id
                JOIN grid_account_configs c ON c.user_id = r.user_id AND c.exchange_connection_id = r.exchange_connection_id
                WHERE r.user_id = %s
                  AND (%s::uuid IS NULL OR r.exchange_connection_id = %s::uuid)
                  AND r.status IN ('STARTING', 'RUNNING', 'STOPPING')
                  AND s.symbol = %s
                  AND s.status NOT IN ('STOPPED', 'STOPPED_BY_SL', 'ERROR')
                ORDER BY s.updated_at DESC
                LIMIT 1
                """,
                (user_id, exchange_connection_id, exchange_connection_id, symbol),
            ).fetchone()

    def set_stop_after_cycle(
        self, user_id: str, run_id: str, enabled: bool, symbol: str | None = None,
    ) -> list[str]:
        """Persist future-cycle policy without changing current exchange state."""
        with self.database.connect() as connection:
            rows = connection.execute(
                """
                UPDATE grid_run_symbols AS managed
                SET stop_after_cycle = %s, updated_at = now()
                FROM grid_runs AS run
                WHERE managed.run_id = run.id
                  AND run.id = %s
                  AND run.user_id = %s
                  AND managed.status IN ('STARTING', 'ENTERING', 'RUNNING', 'RESTARTING')
                  AND (%s::text IS NULL OR managed.symbol = %s)
                RETURNING managed.symbol
                """,
                (enabled, run_id, user_id, symbol, symbol),
            ).fetchall()
        return [str(row["symbol"]) for row in rows]

    def managed_orders_for_exchange_connection(
        self, user_id: str, exchange_connection_id: str,
    ) -> list[dict[str, Any]]:
        with self.database.connect() as connection:
            rows = list(connection.execute(
                """
                SELECT s.run_id, s.symbol, s.status AS symbol_status,
                       o.exchange_order_id, o.role, o.order_type, o.price, o.post_only,
                       'ACCOUNT' AS ownership_scope
                FROM grid_run_symbols s
                JOIN grid_runs r ON r.id = s.run_id
                LEFT JOIN grid_orders o
                  ON o.run_id = s.run_id
                 AND o.symbol = s.symbol
                 AND o.cycle_number = s.cycle_number
                WHERE r.user_id = %s
                  AND r.exchange_connection_id = %s
                  AND r.status IN ('STARTING', 'RUNNING', 'STOPPING')
                  AND s.status NOT IN ('STOPPED', 'STOPPED_BY_SL', 'ERROR')
                ORDER BY s.symbol, o.created_at
                """,
                (user_id, exchange_connection_id),
            ).fetchall())

            rows.extend(connection.execute("""SELECT n.id AS run_id,n.symbol,n.status AS symbol_status,
                o.exchange_order_id,CASE WHEN n.plan->>'gridType'='SHORT' THEN 'SHORT_' || o.kind
                    WHEN o.kind='CLOSE' THEN 'NEUTRAL_CLOSE' ELSE 'NEUTRAL_CELL' END AS role,
                CASE WHEN o.price IS NULL THEN 'Market' ELSE 'Limit' END AS order_type,
                o.price,(o.price IS NOT NULL AND o.time_in_force IS DISTINCT FROM 'FOK') AS post_only,
                'NEUTRAL' AS ownership_scope,n.plan->>'gridType' AS grid_type
                FROM neutral_grid_runs n LEFT JOIN neutral_grid_orders o ON o.run_id=n.id
                WHERE n.user_id=%s AND n.exchange_connection_id=%s AND n.status<>'STOPPED'""",
                (user_id,exchange_connection_id)).fetchall())
            return rows

    def managed_orders_by_exchange_order_ids(self, order_ids: set[str], *, user_id: str, exchange_connection_id: str) -> list[dict[str, Any]]:
        if not order_ids:
            return []
        with self.database.connect() as connection:
            return list(connection.execute(
                """
                SELECT s.run_id, s.symbol, s.status AS symbol_status,
                       o.exchange_order_id, o.role, o.order_type, o.price, o.post_only,
                       'EXACT_ID' AS ownership_scope
                FROM grid_orders o
                JOIN grid_run_symbols s
                  ON s.run_id = o.run_id AND s.symbol = o.symbol
                JOIN grid_runs r ON r.id = o.run_id
                WHERE r.status IN ('STARTING', 'RUNNING', 'STOPPING')
                  AND s.status NOT IN ('STOPPED', 'STOPPED_BY_SL', 'ERROR')
                  AND o.exchange_order_id = ANY(%s)
                  AND r.user_id = %s AND r.exchange_connection_id = %s
                ORDER BY s.symbol, o.created_at
                """,
                (list(order_ids), user_id, exchange_connection_id),
            ).fetchall())

    def neutral_closed_order_keys(
        self, user_id: str, account_id: str, order_ids: set[str],
    ) -> dict[tuple[str, str], str]:
        if not order_ids:
            return {}
        with self.database.connect() as connection:
            rows = connection.execute(
                """SELECT n.symbol, o.exchange_order_id, COALESCE(n.plan->>'gridType','NEUTRAL') AS grid_type
                   FROM neutral_grid_orders o JOIN neutral_grid_runs n ON n.id=o.run_id
                   WHERE n.user_id=%s AND n.exchange_connection_id=%s
                     AND o.exchange_order_id=ANY(%s)
                   UNION ALL
                   SELECT n.symbol,l.item->>'orderId',COALESCE(n.plan->>'gridType','NEUTRAL')
                   FROM neutral_grid_runs n CROSS JOIN LATERAL
                     jsonb_array_elements(COALESCE(n.protection_trigger->'liquidationOrders','[]'::jsonb)) AS l(item)
                   WHERE n.user_id=%s AND n.exchange_connection_id=%s
                     AND n.protection_trigger->>'reason'='LIQUIDATION'
                     AND l.item->>'orderId'=ANY(%s)""",
                (user_id, account_id, sorted(order_ids),user_id,account_id,sorted(order_ids)),
            ).fetchall()
        return {(row['symbol'], str(row['exchange_order_id'])): row['grid_type'] for row in rows}

    def active_final_take_profit(
        self, run_id: str, symbol: str, cycle_number: int,
    ) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            return connection.execute(
                """
                SELECT exchange_order_id, order_link_id, price, quantity, status
                FROM grid_orders
                WHERE run_id = %s AND symbol = %s AND cycle_number = %s
                  AND role = 'FINAL_CLOSE' AND order_type = 'Limit' AND post_only = true
                  AND status = ANY(%s)
                ORDER BY created_at DESC LIMIT 1
                """,
                (
                    run_id, symbol, cycle_number,
                    ['SUBMITTED', 'NEW', 'PARTIALLY_FILLED', 'WAITING_POST_ONLY'],
                ),
            ).fetchone()

    def closed_order_ids_for_exchange_connection(
        self, user_id: str, exchange_connection_id: str,
    ) -> set[str]:
        with self.database.connect() as connection:
            rows = connection.execute(
                """
                SELECT exchange_order_id AS order_id
                FROM grid_orders o
                JOIN grid_runs r ON r.id = o.run_id
                WHERE o.exchange_order_id IS NOT NULL AND r.user_id = %s AND r.exchange_connection_id = %s
                UNION
                SELECT s.final_close_order_id AS order_id
                FROM grid_run_symbols s
                JOIN grid_runs r ON r.id = s.run_id
                WHERE s.final_close_order_id IS NOT NULL AND r.user_id = %s AND r.exchange_connection_id = %s
                UNION
                SELECT completed.final_close_order_id AS order_id
                FROM grid_completed_cycles completed
                JOIN grid_runs r ON r.id = completed.run_id
                WHERE completed.final_close_order_id IS NOT NULL AND r.user_id = %s AND r.exchange_connection_id = %s
                """,
                (user_id, exchange_connection_id) * 3,
            ).fetchall()
        return {str(row["order_id"]) for row in rows if row.get("order_id")}

    def create_run(
        self, user_id: str, exchange: str, trading_mode: str, exchange_connection_id: str,
        plans: list[dict[str, Any]], session_risk: Any,
    ) -> str:
        if any(plan.get('sellStrategy', 'POSITION_AVERAGE') not in {'POSITION_AVERAGE','SOURCE_PAIRS_V1'} for plan in plans):
            raise ValueError('The legacy OWN_SOURCE mode was removed. Choose average-entry-price pricing or Source pairs.')
        run_id = str(uuid.uuid4())
        with self.database.connect() as connection:
            connection.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (exchange_connection_id,))
            neutral_owners = connection.execute("""SELECT symbol FROM neutral_grid_runs
                WHERE exchange_connection_id=%s AND status<>'STOPPED' AND symbol=ANY(%s)""",
                (exchange_connection_id, [plan['symbol'] for plan in plans])).fetchall()
            if neutral_owners:
                raise ValueError('Coins are occupied by the neutral Grid: ' + ', '.join(row['symbol'] for row in neutral_owners))
            protection = connection.execute(
                "SELECT session_profit_protection_enabled FROM grid_account_configs WHERE user_id=%s AND exchange_connection_id=%s FOR UPDATE",
                (user_id, exchange_connection_id),
            ).fetchone()
            connection.execute(
                """
                INSERT INTO grid_runs (
                    id, user_id, exchange, trading_mode, exchange_connection_id,
                    status, session_risk_usdt
                ) VALUES (%s, %s, %s, %s, %s, 'STARTING', %s)
                """,
                (run_id, user_id, exchange, trading_mode, exchange_connection_id, session_risk),
            )
            for plan in plans:
                connection.execute(
                    """
                    INSERT INTO grid_run_symbols (
                        run_id, symbol, status, investment_usdt, leverage, grid_count,
                        center_price, lower_price, upper_price, step_pct,
                        quantity_per_cell, initial_market_quantity, take_profit_price,
                        stop_loss_price, maker_fee_rate, taker_fee_rate,
                        min_net_profit_usdt, planned_stop_loss_risk_usdt,
                        range_mode, requested_range_pct, take_profit_buffer_pct,
                        stop_loss_pct, tick_size, automation_controls
                    ) VALUES (
                        %s, %s, 'STARTING', %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                    )
                    """,
                    (
                        run_id, plan["symbol"], plan["investmentUsdt"], plan["leverage"], plan["gridCount"],
                        plan["centerPrice"], plan["lowerPrice"], plan["upperPrice"], plan["stepPct"],
                        plan["qtyPerCell"], plan["initialMarketQty"], plan["takeProfitPrice"],
                        plan.get("stopLossPrice"), plan["makerFeeRate"], plan["takerFeeRate"],
                        plan["minNetProfitUsdt"], plan.get("plannedStopLossRiskUsdt"),
                        plan["rangeMode"], plan.get("requestedRangePct"),
                        plan["takeProfitBufferPct"], plan.get("stopLossPct"),
                        plan["instrument"]["tickSize"],
                        Jsonb(plan.get("automationControls", GridAutomationSettings().model_dump())),
                    ),
                )
                connection.execute(
                    "UPDATE grid_run_symbols SET buy_trailing_enabled = (SELECT exchange='BINANCE' FROM grid_runs WHERE id=grid_run_symbols.run_id), buy_trailing_state=NULL, buy_trailing_floor=NULL, average_sell_reprice_enabled = true, average_sell_basis_enabled = false, adaptive_ladder_enabled = false, buy_reentry_enabled = false, buy_reentry_state = NULL, sell_reseed_state = NULL, budget_margin_enabled = true, budget_margin_rebalance_enabled = true, sell_retarget_enabled = true, partial_buy_sells_enabled = true, partial_remainder_guard = true, opening_freeze_enabled = true, opening_freeze = NULL, geometry_parameters = %s, initial_tp_reserve_quantity = %s, cycle_limit = %s, cycle_start_number = cycle_number, sell_strategy = %s WHERE run_id = %s AND symbol = %s",
                    (Jsonb(plan["geometryParameters"]) if plan.get("geometryParameters") else None, plan.get("initialTpReserveQty", "0"), plan.get("maxCycles"), plan.get("sellStrategy", "POSITION_AVERAGE"), run_id, plan["symbol"]),
                )
                connection.execute("UPDATE grid_run_symbols SET reserve_first=%s WHERE run_id=%s AND symbol=%s",
                    (Jsonb(plan["reserveFirst"]) if plan.get("reserveFirst") else None,run_id,plan["symbol"]))
                connection.execute("UPDATE grid_run_symbols SET entry_price=%s WHERE run_id=%s AND symbol=%s",
                                   (plan.get("entryPrice"), run_id, plan["symbol"]))
                connection.execute("UPDATE grid_run_symbols SET buy_streak_limit=%s,buy_streak_state=NULL WHERE run_id=%s AND symbol=%s",
                                   (plan.get("buyStreakLimit"), run_id, plan["symbol"]))
                connection.execute("UPDATE grid_run_symbols SET budget_allocation_policy=%s WHERE run_id=%s AND symbol=%s",
                                   (plan.get("budgetAllocation", "LEGACY"), run_id, plan["symbol"]))
                apply_flexible_policy(connection, run_id, plan["symbol"])
                connection.execute("UPDATE grid_run_symbols SET auto_margin_enabled=%s,auto_margin_state=NULL,auto_margin_revision=auto_margin_revision+1 WHERE run_id=%s AND symbol=%s",
                                   (plan.get("autoMarginEnabled", False), run_id, plan["symbol"]))
                connection.execute("UPDATE grid_run_symbols SET downside_protection_enabled=%s, downside_profit_buffer_pct=%s WHERE run_id=%s AND symbol=%s",
                                   (plan.get("downsideProtectionEnabled", False), plan.get("downsideProfitBufferPct", 0), run_id, plan["symbol"]))
                for level_index, price in enumerate(plan["prices"]):
                    connection.execute(
                        "INSERT INTO grid_levels (run_id, symbol, level_index, price) VALUES (%s, %s, %s, %s)",
                        (run_id, plan["symbol"], level_index, price),
                    )
            connection.execute(
                "INSERT INTO grid_commands (user_id, run_id, command) VALUES (%s, %s, 'START')",
                (user_id, run_id),
            )
        return run_id

    def add_run_symbol(self, run_id: str, plan: dict[str, Any], *, connection: Any = None) -> None:
        if plan.get('sellStrategy', 'POSITION_AVERAGE') not in {'POSITION_AVERAGE','SOURCE_PAIRS_V1'}:
            raise ValueError('The legacy OWN_SOURCE mode was removed. Choose average-entry-price pricing or Source pairs.')
        with (nullcontext(connection) if connection is not None else self.database.connect()) as connection:
            current = connection.execute(
                """
                SELECT status, cycle_number
                FROM grid_run_symbols
                WHERE run_id = %s AND symbol = %s
                FOR UPDATE
                """,
                (run_id, plan["symbol"]),
            ).fetchone()
            if current and current["status"] not in {"STOPPED", "STOPPED_BY_SL", "ERROR"}:
                raise GridSymbolAlreadyActiveError(
                    "This coin is already in the active Grid session."
                )
            if current:
                connection.execute(
                    """
                    INSERT INTO grid_completed_cycles (
                        run_id, symbol, cycle_number, status, completed_cells,
                        grid_profit_usdt, final_close_order_id, final_close_pnl_usdt,
                        close_method, started_at, stopped_at, updated_at,
                        plan_snapshot, levels_snapshot
                    )
                    SELECT run_id, symbol, cycle_number, status, completed_cells,
                           grid_profit_usdt, final_close_order_id, final_close_pnl_usdt,
                           close_method, started_at, COALESCE(stopped_at, now()), now(),
                           to_jsonb(current),
                           (SELECT jsonb_agg(jsonb_build_object('level_index', level_index, 'price', price)
                                             ORDER BY level_index)
                            FROM grid_levels WHERE run_id = current.run_id AND symbol = current.symbol)
                    FROM grid_run_symbols AS current
                    WHERE current.run_id = %s AND current.symbol = %s
                    ON CONFLICT (run_id, symbol, cycle_number) DO NOTHING
                    """,
                    (run_id, plan["symbol"]),
                )
                connection.execute(
                    "DELETE FROM grid_levels WHERE run_id = %s AND symbol = %s",
                    (run_id, plan["symbol"]),
                )
                connection.execute(
                    """
                    UPDATE grid_run_symbols SET
                        status = 'STARTING', cycle_number = cycle_number + 1,
                        investment_usdt = %s, leverage = %s, grid_count = %s,
                        center_price = %s, lower_price = %s, upper_price = %s,
                        step_pct = %s, quantity_per_cell = %s,
                        initial_market_quantity = %s, take_profit_price = %s,
                        stop_loss_price = %s, maker_fee_rate = %s,
                        taker_fee_rate = %s, min_net_profit_usdt = %s,
                        planned_stop_loss_risk_usdt = %s,
                        range_mode = %s, requested_range_pct = %s,
                        take_profit_buffer_pct = %s, stop_loss_pct = %s,
                        tick_size = %s, completed_cells = 0,
                        grid_profit_usdt = 0, restart_count = restart_count + 1,
                        final_close_order_id = NULL, final_close_pnl_usdt = NULL,
                        close_method = NULL, error_text = NULL, config_override = NULL, restoration_state = NULL,
                        stop_after_cycle = false, buy_paused = false, buy_pause_state = 'ACTIVE',
                        buy_pause_error = NULL, buy_pause_command_id = NULL, started_at = now(),
                        stopped_at = NULL, updated_at = now()
                    WHERE run_id = %s AND symbol = %s
                    """,
                    (
                        plan["investmentUsdt"], plan["leverage"], plan["gridCount"],
                        plan["centerPrice"], plan["lowerPrice"], plan["upperPrice"],
                        plan["stepPct"], plan["qtyPerCell"], plan["initialMarketQty"],
                        plan["takeProfitPrice"], plan.get("stopLossPrice"),
                        plan["makerFeeRate"], plan["takerFeeRate"],
                        plan["minNetProfitUsdt"], plan.get("plannedStopLossRiskUsdt"),
                        plan["rangeMode"], plan.get("requestedRangePct"),
                        plan["takeProfitBufferPct"], plan.get("stopLossPct"),
                        plan["instrument"]["tickSize"], run_id, plan["symbol"],
                    ),
                )
            else:
                connection.execute(
                    """
                    INSERT INTO grid_run_symbols (
                        run_id, symbol, status, investment_usdt, leverage, grid_count,
                        center_price, lower_price, upper_price, step_pct,
                        quantity_per_cell, initial_market_quantity, take_profit_price,
                        stop_loss_price, maker_fee_rate, taker_fee_rate,
                        min_net_profit_usdt, planned_stop_loss_risk_usdt,
                        range_mode, requested_range_pct, take_profit_buffer_pct,
                        stop_loss_pct, tick_size
                    ) VALUES (
                        %s, %s, 'STARTING', %s, %s, %s, %s, %s, %s, %s,
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                    )
                    """,
                    (
                        run_id, plan["symbol"], plan["investmentUsdt"], plan["leverage"], plan["gridCount"],
                        plan["centerPrice"], plan["lowerPrice"], plan["upperPrice"], plan["stepPct"],
                        plan["qtyPerCell"], plan["initialMarketQty"], plan["takeProfitPrice"],
                        plan.get("stopLossPrice"), plan["makerFeeRate"], plan["takerFeeRate"],
                        plan["minNetProfitUsdt"], plan.get("plannedStopLossRiskUsdt"),
                        plan["rangeMode"], plan.get("requestedRangePct"),
                        plan["takeProfitBufferPct"], plan.get("stopLossPct"),
                        plan["instrument"]["tickSize"],
                    ),
                )
            connection.execute(
                "UPDATE grid_run_symbols SET buy_trailing_enabled = (SELECT exchange='BINANCE' FROM grid_runs WHERE id=grid_run_symbols.run_id), buy_trailing_state=NULL, buy_trailing_floor=NULL, average_sell_reprice_enabled = true, average_sell_basis_enabled = false, adaptive_ladder_enabled = false, buy_reentry_enabled = false, buy_reentry_state = NULL, sell_reseed_state = NULL, budget_margin_enabled = true, budget_margin_rebalance_enabled = true, sell_retarget_enabled = true, partial_buy_sells_enabled = true, partial_remainder_guard = true, opening_freeze_enabled = true, opening_freeze = NULL, geometry_parameters = %s, initial_tp_reserve_quantity = %s, cycle_limit = %s, cycle_start_number = cycle_number, sell_strategy = %s WHERE run_id = %s AND symbol = %s",
                (Jsonb(plan["geometryParameters"]) if plan.get("geometryParameters") else None, plan.get("initialTpReserveQty", "0"), plan.get("maxCycles"), plan.get("sellStrategy", "POSITION_AVERAGE"), run_id, plan["symbol"]),
            )
            connection.execute("UPDATE grid_run_symbols SET reserve_first=%s WHERE run_id=%s AND symbol=%s",
                (Jsonb(plan["reserveFirst"]) if plan.get("reserveFirst") else None,run_id,plan["symbol"]))
            connection.execute("UPDATE grid_run_symbols SET entry_price=%s WHERE run_id=%s AND symbol=%s",
                               (plan.get("entryPrice"), run_id, plan["symbol"]))
            connection.execute("UPDATE grid_run_symbols SET buy_streak_limit=%s,buy_streak_state=NULL,buy_streak_revision=buy_streak_revision+1 WHERE run_id=%s AND symbol=%s",
                               (plan.get("buyStreakLimit"), run_id, plan["symbol"]))
            connection.execute(
                """UPDATE grid_run_symbols SET automation_controls=%s,
                   automation_revision=automation_revision+1, grid_shift_state=NULL
                   WHERE run_id=%s AND symbol=%s""",
                (Jsonb(plan.get("automationControls", GridAutomationSettings().model_dump())), run_id, plan["symbol"]),
            )
            connection.execute("UPDATE grid_run_symbols SET budget_allocation_policy=%s WHERE run_id=%s AND symbol=%s",
                               (plan.get("budgetAllocation", "LEGACY"), run_id, plan["symbol"]))
            apply_flexible_policy(connection, run_id, plan["symbol"])
            connection.execute("UPDATE grid_run_symbols SET auto_margin_enabled=%s,auto_margin_state=NULL,auto_margin_revision=auto_margin_revision+1 WHERE run_id=%s AND symbol=%s",
                               (plan.get("autoMarginEnabled", False), run_id, plan["symbol"]))
            connection.execute("UPDATE grid_run_symbols SET downside_protection_enabled=%s, downside_profit_buffer_pct=%s, downside_protection_state=NULL, downside_protection_revision=downside_protection_revision+1 WHERE run_id=%s AND symbol=%s",
                               (plan.get("downsideProtectionEnabled", False), plan.get("downsideProfitBufferPct", 0), run_id, plan["symbol"]))
            for level_index, price in enumerate(plan["prices"]):
                connection.execute(
                    "INSERT INTO grid_levels (run_id, symbol, level_index, price) VALUES (%s, %s, %s, %s)",
                    (run_id, plan["symbol"], level_index, price),
                )

    def addition_conflicts(self, user_id: str, account_id: str, *, connection: Any = None) -> list[dict[str, Any]]:
        with (nullcontext(connection) if connection is not None else self.database.connect()) as connection:
            return list(connection.execute(
                """
                SELECT s.symbol, 'GRID' AS owner FROM grid_run_symbols s
                JOIN grid_runs r ON r.id = s.run_id
                WHERE r.user_id = %s AND r.exchange_connection_id = %s
                  AND r.status IN ('STARTING','RUNNING','STOPPING')
                  AND s.status NOT IN ('STOPPED','STOPPED_BY_SL','ERROR')
                UNION
                SELECT symbol, 'NEUTRAL' AS owner FROM neutral_grid_runs
                WHERE user_id = %s AND exchange_connection_id = %s AND status<>'STOPPED'
                UNION
                SELECT symbol, 'CALCULATOR' AS owner FROM calculator_orders
                WHERE user_id = %s AND exchange_connection_id = %s
                  AND status IN ('SUBMITTING','ENTRY_OPEN','ACTIVE','CLOSING_MANUAL','NEEDS_ATTENTION')
                """, (user_id, account_id, user_id, account_id, user_id, account_id),
            ).fetchall())

    def cycle_report(
        self, user_id: str, exchange_connection_id: str, run_id: str,
        symbol: str, cycle_number: int,
    ) -> dict[str, Any] | None:
        """Return only facts owned by this account and exact completed cycle."""
        with self.database.connect() as connection:
            row = connection.execute(
                """
                SELECT completed.*, r.exchange, r.trading_mode,
                       r.started_at AS run_started_at,
                       CASE WHEN current.cycle_number = completed.cycle_number
                            THEN to_jsonb(current) ELSE NULL END AS current_plan
                FROM (
                    SELECT c.run_id, c.symbol, c.cycle_number, c.status,
                           c.completed_cells, c.grid_profit_usdt, c.final_close_order_id,
                           c.final_close_pnl_usdt, c.close_method, c.started_at,
                           c.stopped_at, c.updated_at, c.plan_snapshot, c.levels_snapshot,
                           c.plan_snapshot->>'sell_strategy' AS sell_strategy
                    FROM grid_completed_cycles c
                    UNION ALL
                    SELECT s.run_id, s.symbol, s.cycle_number, s.status,
                           s.completed_cells, s.grid_profit_usdt, s.final_close_order_id,
                           s.final_close_pnl_usdt, s.close_method, s.started_at,
                           s.stopped_at, s.updated_at, NULL::jsonb, NULL::jsonb, s.sell_strategy
                    FROM grid_run_symbols s
                    WHERE s.status IN ('STOPPED', 'STOPPED_BY_SL', 'ERROR')
                      AND NOT EXISTS (
                          SELECT 1 FROM grid_completed_cycles c
                          WHERE c.run_id = s.run_id AND c.symbol = s.symbol
                            AND c.cycle_number = s.cycle_number)
                ) completed
                JOIN grid_runs r ON r.id = completed.run_id
                LEFT JOIN grid_run_symbols current
                  ON current.run_id = completed.run_id AND current.symbol = completed.symbol
                WHERE r.user_id = %s AND r.exchange_connection_id = %s
                  AND completed.run_id = %s AND completed.symbol = %s
                  AND completed.cycle_number = %s
                """,
                (user_id, exchange_connection_id, run_id, symbol, cycle_number),
            ).fetchone()
            if not row:
                return None
            plan = row.get("plan_snapshot") or row.get("current_plan")
            levels = row.get("levels_snapshot")
            if levels is None and row.get("current_plan"):
                levels = connection.execute(
                    """SELECT level_index, price FROM grid_levels
                       WHERE run_id = %s AND symbol = %s ORDER BY level_index""",
                    (run_id, symbol),
                ).fetchall()
            orders = connection.execute(
                """SELECT id, cycle_number, level_index, exchange_order_id,
                          order_link_id, role, side, order_type, price, quantity,
                          status, reduce_only, post_only, paired_order_id,
                          extra_buy_batch_id, trading_retired, restoration_id, executed_quantity,
                          closed_pnl_usdt, created_at, updated_at
                   FROM grid_orders WHERE run_id = %s AND symbol = %s
                     AND cycle_number = %s ORDER BY created_at, id""",
                (run_id, symbol, cycle_number),
            ).fetchall()
            restorations = connection.execute('SELECT * FROM grid_restorations WHERE run_id=%s AND symbol=%s AND cycle_number=%s ORDER BY created_at,id',
                                              (run_id,symbol,cycle_number)).fetchall()
            pairs = connection.execute('SELECT * FROM grid_lifebuoys WHERE run_id=%s AND symbol=%s AND cycle_number=%s',
                                       (run_id,symbol,cycle_number)).fetchall()
            return {"cycle": dict(row), "plan": plan, "levels": list(levels or []), "orders": list(orders),
                    "restorations": list(restorations), "lifebuoys": list(pairs)}

    def add_run_symbols(self, user_id: str, run_id: str, plans: list[dict[str, Any]], config: dict[str, Any]) -> list[str]:
        if any(plan.get('sellStrategy', 'POSITION_AVERAGE') not in {'POSITION_AVERAGE','SOURCE_PAIRS_V1'} for plan in plans):
            raise ValueError('The legacy OWN_SOURCE mode was removed. Choose average-entry-price pricing or Source pairs.')
        with self.database.connect() as connection:
            run = connection.execute("SELECT * FROM grid_runs WHERE id = %s AND user_id = %s FOR UPDATE", (run_id,user_id)).fetchone()
            if not run or run['status'] != 'RUNNING' or run.get('stop_requested'):
                raise GridSymbolAlreadyActiveError('The session is already stopping or has completed.')
            account_id = str(run['exchange_connection_id'])
            connection.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (account_id,))
            protection = connection.execute(
                "SELECT session_profit_protection_enabled FROM grid_account_configs WHERE user_id=%s AND exchange_connection_id=%s FOR UPDATE",
                (user_id, account_id),
            ).fetchone()
            conflicts = self.addition_conflicts(user_id, account_id, connection=connection)
            wanted = {plan['symbol'] for plan in plans}
            if len(wanted) != len(plans):
                raise ValueError('The coins in the package should not be repeated.')
            occupied = [row for row in conflicts if row['symbol'] in wanted]
            if occupied:
                raise GridSymbolAlreadyActiveError('Coins are already taken: ' + ', '.join(row['symbol'] + ' · ' + row['owner'] for row in occupied))
            if len({row['symbol'] for row in conflicts if row['owner']=='GRID'}) + len(wanted) > 12:
                raise ValueError('There can be no more than 12 active coins in a session.')
            for plan in plans:
                self.add_run_symbol(run_id, plan, connection=connection)
                per_symbol = {**config, 'symbols': [row for row in config['symbols'] if row['symbol']==plan['symbol']]}
                connection.execute("UPDATE grid_run_symbols SET config_override = %s WHERE run_id=%s AND symbol=%s", (Jsonb(per_symbol),run_id,plan['symbol']))
            return [plan['symbol'] for plan in plans]

    def enqueue(
        self, user_id: str, run_id: str | None, command: str, *, symbol: str | None = None,
        amount_usdt: Any = None, take_profit: Any = None, stop_loss: Any = None,
        exchange_connection_id: str | None = None, exchange_order_id: str | None = None,
        margin_mode: str | None = None, calculator_order_id: str | None = None,
        expected_generation: str | None = None, expected_revision: int | None = None,
        connection=None,
    ) -> int:
        with (nullcontext(connection) if connection is not None else self.database.connect()) as connection:
            policy = None
            if command in {'PAUSE_BUYS', 'RESUME_BUYS'}:
                policy = connection.execute('''SELECT s.* FROM grid_run_symbols s
                    JOIN grid_runs r ON r.id=s.run_id WHERE s.run_id=%s AND s.symbol=%s
                    AND r.user_id=%s FOR UPDATE OF s''', (run_id, symbol, user_id)).fetchone()
                if not policy or policy['status'] != 'RUNNING':
                    raise ValueError('BUY policy requires a running owned cycle')
                if ((expected_generation is not None and str(policy['cycle_generation']) != expected_generation) or
                        (expected_revision is not None and policy['buy_policy_revision'] != expected_revision)):
                    raise ValueError('The BUY cycle or policy has changed. Update your card.')
                if command == 'RESUME_BUYS' and policy['buy_pause_state'] != 'PAUSED':
                    raise ValueError('BUY cancellation is not confirmed')
                if policy.get('buy_pause_command_id'):
                    connection.execute("UPDATE grid_commands SET status='ERROR', "
                        "error_text='Superseded by manual BUY policy', processed_at=now() WHERE id=%s",
                        (policy['buy_pause_command_id'],))
                # Admission and MANUAL ownership are persisted at request time,
                # before the worker can process an older AUTO/RESUME decision.
                connection.execute('''UPDATE grid_run_symbols SET buy_policy_revision=buy_policy_revision+1,
                    buy_pause_origin=CASE WHEN %s THEN 'MANUAL' ELSE buy_pause_origin END,
                    buy_paused=CASE WHEN %s THEN true ELSE buy_paused END,
                    buy_pause_state=CASE WHEN %s AND buy_pause_state!='PAUSED' THEN 'PAUSING' ELSE buy_pause_state END,
                    auto_buy_enabled=false, auto_buy_generation=NULL, updated_at=now()
                    WHERE run_id=%s AND symbol=%s''',
                    (command=='PAUSE_BUYS', command=='PAUSE_BUYS', command=='PAUSE_BUYS', run_id, symbol))
            row = connection.execute(
                """
                INSERT INTO grid_commands (
                    user_id, run_id, command, symbol, amount_usdt,
                    take_profit_price, stop_loss_price,
                    exchange_connection_id, exchange_order_id, margin_mode,
                    calculator_order_id
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id
                """,
                (
                    user_id, run_id, command, symbol, amount_usdt, take_profit, stop_loss,
                    exchange_connection_id, exchange_order_id,
                    margin_mode, calculator_order_id,
                ),
            ).fetchone()
            if policy:
                connection.execute('''UPDATE grid_commands SET policy_cycle_generation=%s,
                    policy_revision=%s,policy_origin='MANUAL' WHERE id=%s''',
                    (policy['cycle_generation'], policy['buy_policy_revision']+1, row['id']))
                connection.execute('''UPDATE grid_run_symbols SET buy_pause_command_id=%s
                    WHERE run_id=%s AND symbol=%s''',
                    (row['id'] if command=='PAUSE_BUYS' else None, run_id, symbol))
        return int(row["id"])

    def buy_policy_request(self, user_id: str, account_id: str, run_id: str,
                           symbol: str, generation: str, revision: int,
                           paused: bool, command_id: int | None = None) -> dict | None:
        # Existing immutable command proof resolves a lost acceptance response.
        # This read never reserves a revision, enqueues or calls an exchange.
        with self.database.connect() as connection:
            rows = connection.execute("""SELECT g.* FROM grid_commands g
                JOIN grid_runs r ON r.id=g.run_id
                JOIN exchange_connections a ON a.id=r.exchange_connection_id
                WHERE r.id=%s AND r.user_id=%s AND g.user_id=%s
                  AND r.exchange_connection_id=%s AND a.user_id=%s
                  AND r.trading_mode='DEMO' AND a.trading_mode='DEMO'
                  AND g.symbol=%s AND g.command=%s AND g.policy_origin='MANUAL'
                  AND g.policy_cycle_generation=%s AND g.policy_revision=%s
                  AND (%s::bigint IS NULL OR g.id=%s)
                ORDER BY g.id LIMIT 2""",
                (run_id, user_id, user_id, account_id, user_id, symbol,
                 'PAUSE_BUYS' if paused else 'RESUME_BUYS', generation,
                 revision + 1, command_id, command_id)).fetchall()
        if len(rows) > 1:
            raise ValueError('The original BUY command is ambiguous. Journal reconciliation is required.')
        return rows[0] if rows else None

    def symbol_action_request(self, user_id: str, account_id: str, request_id: str, command: str = 'KEEP_POSITION') -> dict | None:
        # Reuse the durable request UUID column; command kind remains mandatory.
        with self.database.connect() as connection:
            return connection.execute("""SELECT g.*,s.status AS symbol_status,s.cycle_generation AS current_generation,s.cycle_number AS current_cycle_number FROM grid_commands g JOIN grid_runs r ON r.id=g.run_id LEFT JOIN grid_run_symbols s ON s.run_id=g.run_id AND s.symbol=g.symbol
                WHERE g.user_id=%s AND r.user_id=%s AND g.exchange_connection_id=%s
                  AND r.exchange_connection_id=%s AND r.trading_mode='DEMO'
                  AND g.stop_request_id=%s AND g.command=%s""",
                (user_id,user_id,account_id,account_id,request_id,command)).fetchone()

    # Durable UUID-backed Demo symbol actions. RESTART_SYMBOL reuses the
    # STOP_SYMBOL admission sets; its restart steps/calculation stay in the worker.
    SYMBOL_ACTION_COMMANDS = frozenset({'KEEP_POSITION','STOP_SYMBOL','RESTART_SYMBOL'})

    @staticmethod
    def _symbol_action_run_statuses(command: str) -> list[str]:
        return ['RUNNING'] if command=='KEEP_POSITION' else ['STARTING','RUNNING']

    @staticmethod
    def _confirmed_symbol_action_row(connection, run_id: str, symbol: str, generation: str, revision: int, command: str) -> dict:
        statuses=['RUNNING'] if command=='KEEP_POSITION' else ['STARTING','ENTERING','RUNNING','POSITION_ONLY']
        row=connection.execute("""SELECT * FROM grid_run_symbols WHERE run_id=%s AND symbol=%s
            AND cycle_generation=%s AND cycle_policy_revision=%s AND status=ANY(%s) FOR UPDATE""",(run_id,symbol,generation,revision,statuses)).fetchone()
        if not row:
            raise ValueError('The cycle or cycle policy has changed. Refresh the confirmation.')
        return row

    def enqueue_symbol_action_request(self, user_id: str, account_id: str, run_id: str,
                             request_id: str, symbol: str, generation: str, revision: int, command: str = 'KEEP_POSITION') -> dict:
        if command not in self.SYMBOL_ACTION_COMMANDS:raise ValueError('Unsupported Grid action')
        proof=[dict(symbol=symbol,cycleGeneration=generation,policyRevision=revision)]
        with self.database.connect() as connection:
            connection.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',
                (f'stop-request:{user_id}:{account_id}:{request_id}',))
            existing=connection.execute("""SELECT * FROM grid_commands WHERE user_id=%s
                AND exchange_connection_id=%s AND stop_request_id=%s""",(user_id,account_id,request_id)).fetchone()
            if existing:
                if existing['command']!=command or str(existing['run_id'])!=run_id or existing['stop_request_targets']!=proof:
                    raise ValueError('This identifier already belongs to another operation.')
                return existing
            run=connection.execute("""SELECT id FROM grid_runs WHERE id=%s AND user_id=%s
                AND exchange_connection_id=%s AND trading_mode='DEMO'
                AND status=ANY(%s) AND NOT stop_requested FOR UPDATE""",(run_id,user_id,account_id,self._symbol_action_run_statuses(command))).fetchone()
            if not run:
                raise ValueError('The Grid session has changed. Refresh the confirmation.')
            self._confirmed_symbol_action_row(connection,run_id,symbol,generation,revision,command)
            pending=connection.execute("""SELECT id FROM grid_commands WHERE run_id=%s
                AND status IN ('PENDING','PROCESSING') AND (symbol=%s OR command='STOP_ALL') LIMIT 1""",(run_id,symbol)).fetchone()
            if pending:
                raise ValueError('Wait for the original Grid operation to finish.')
            command_id=self.enqueue(user_id,run_id,command,symbol=symbol,
                                    exchange_connection_id=account_id,connection=connection)
            return connection.execute('UPDATE grid_commands SET stop_request_id=%s,stop_request_targets=%s WHERE id=%s RETURNING *',
                (request_id,Jsonb(proof),command_id)).fetchone()

    def validate_symbol_action_request(self, command: dict) -> None:
        # The worker already holds the run lock. Validate before opening a native client.
        with self.database.connect() as connection:
            saved=connection.execute("""SELECT g.* FROM grid_commands g JOIN grid_runs r ON r.id=g.run_id
                WHERE g.id=%s AND g.user_id=%s AND g.exchange_connection_id=%s AND g.run_id=%s
                  AND g.stop_request_id=%s AND g.command=%s
                  AND r.user_id=g.user_id AND r.exchange_connection_id=g.exchange_connection_id
                  AND r.trading_mode='DEMO' AND r.status=ANY(%s) AND NOT r.stop_requested""",
                (command['id'],command['user_id'],command['exchange_connection_id'],command['run_id'],command['stop_request_id'],command['command'],self._symbol_action_run_statuses(command['command']))).fetchone()
            if saved and saved['command'] not in self.SYMBOL_ACTION_COMMANDS:
                raise ValueError('The original command is unconfirmed.')
            targets=saved.get('stop_request_targets') if saved else None
            if not targets or len(targets)!=1 or targets[0]['symbol']!=saved['symbol'] or type(targets[0].get('policyRevision')) is not int:
                raise ValueError('The original command is unconfirmed.')
            self._confirmed_symbol_action_row(connection,str(saved['run_id']),saved['symbol'],targets[0]['cycleGeneration'],targets[0]['policyRevision'],saved['command'])

    def stop_request(self, user_id: str, account_id: str, request_id: str) -> dict | None:
        with self.database.connect() as connection:
            return connection.execute("""SELECT g.*,r.status AS run_status FROM grid_commands g JOIN grid_runs r ON r.id=g.run_id
                WHERE g.user_id=%s AND g.exchange_connection_id=%s AND g.stop_request_id=%s AND g.command='STOP_ALL'""",
                (user_id,account_id,request_id)).fetchone()

    @staticmethod
    def _confirmed_stop_rows(connection, run_id: str, targets: list[dict]) -> list[dict]:
        rows=connection.execute("""SELECT * FROM grid_run_symbols WHERE run_id=%s
            AND status NOT IN ('STOPPED','STOPPED_BY_SL') ORDER BY symbol FOR UPDATE""",(run_id,)).fetchall()
        current=[dict(symbol=row['symbol'],cycleGeneration=str(row['cycle_generation']),
                      policyRevision=row['cycle_policy_revision']) for row in rows]
        if not current or current != targets:
            raise ValueError('The cycle or cycle policy has changed. Refresh the confirmation.')
        return rows

    def enqueue_stop_request(self, user_id: str, account_id: str, run_id: str,
                             request_id: str, targets: list[dict]) -> dict:
        with self.database.connect() as connection:
            connection.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',
                (f'stop-request:{user_id}:{account_id}:{request_id}',))
            existing=connection.execute("""SELECT * FROM grid_commands WHERE user_id=%s
                AND exchange_connection_id=%s AND stop_request_id=%s""",
                (user_id,account_id,request_id)).fetchone()
            if existing:
                if existing['command']!='STOP_ALL' or str(existing['run_id']) != run_id or existing['stop_request_targets'] != targets:
                    raise ValueError('The Grid session has changed. Refresh the confirmation.')
                return existing
            run=connection.execute("""SELECT id FROM grid_runs WHERE id=%s AND user_id=%s
                AND exchange_connection_id=%s AND trading_mode='DEMO'
                AND status IN ('STARTING','RUNNING') AND NOT stop_requested FOR UPDATE""",
                (run_id,user_id,account_id)).fetchone()
            if not run:
                raise ValueError('The Grid session has changed. Refresh the confirmation.')
            pending=connection.execute("""SELECT id FROM grid_commands WHERE run_id=%s
                AND command='STOP_ALL' AND status IN ('PENDING','PROCESSING') LIMIT 1""",(run_id,)).fetchone()
            if pending:
                raise ValueError('Management is temporarily unavailable: wait for the current grid operation to complete.')
            self._confirmed_stop_rows(connection,run_id,targets)
            command_id=self.enqueue(user_id,run_id,'STOP_ALL',exchange_connection_id=account_id,connection=connection)
            return connection.execute('UPDATE grid_commands SET stop_request_id=%s,stop_request_targets=%s WHERE id=%s RETURNING *',
                (request_id,Jsonb(targets),command_id)).fetchone()

    def begin_confirmed_stop(self, command: dict) -> list[dict]:
        """Validate the whole original Demo target set before any native side effect."""
        with self.database.connect() as connection:
            saved=connection.execute("""SELECT * FROM grid_commands WHERE id=%s AND user_id=%s
                AND exchange_connection_id=%s AND run_id=%s AND stop_request_id=%s
                AND command='STOP_ALL' AND status IN ('PENDING','PROCESSING')""",
                (command['id'],command['user_id'],command['exchange_connection_id'],
                 command['run_id'],command['stop_request_id'])).fetchone()
            if not saved or not saved.get('stop_request_targets'):
                raise ValueError('Refresh the stop confirmation: generation and revision are unconfirmed.')
            run=connection.execute("""SELECT id FROM grid_runs WHERE id=%s AND user_id=%s
                AND exchange_connection_id=%s AND trading_mode='DEMO'
                AND status IN ('STARTING','RUNNING') AND NOT stop_requested FOR UPDATE""",
                (saved['run_id'],saved['user_id'],saved['exchange_connection_id'])).fetchone()
            if not run:
                raise ValueError('The Grid session has changed. Refresh the confirmation.')
            rows=self._confirmed_stop_rows(connection,str(saved['run_id']),saved['stop_request_targets'])
            connection.execute("UPDATE grid_runs SET status='STOPPING',stop_requested=true,updated_at=now() WHERE id=%s",(saved['run_id'],))
            return rows

    def cycle_policy_request(self, user_id: str, account_id: str, request_id: str) -> dict | None:
        with self.database.connect() as connection:
            return connection.execute('''SELECT * FROM grid_commands
                WHERE user_id=%s AND exchange_connection_id=%s AND cycle_request_id=%s
                  AND command IN ('STOP_AFTER_CYCLE','RESUME_CYCLES')''',
                (user_id, account_id, request_id)).fetchone()

    def enqueue_cycle_policy(self, user_id: str, account_id: str, run_id: str,
                             request_id: str, command: str, symbol: str | None,
                             payload: dict) -> dict:
        # Reserve the exact confirmed generations/revisions atomically with the
        # command. A replay returns its original reservation, never a new one.
        with self.database.connect() as connection:
            connection.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',
                               (f'cycle-request:{user_id}:{account_id}:{request_id}',))
            existing = connection.execute('''SELECT * FROM grid_commands WHERE user_id=%s
                AND exchange_connection_id=%s AND cycle_request_id=%s''',
                (user_id,account_id,request_id)).fetchone()
            if existing:
                if existing['cycle_request_payload']['request'] != payload['request']:
                    raise ValueError('This operation identifier already belongs to a different cycle change.')
                return existing
            run = connection.execute('''SELECT * FROM grid_runs WHERE id=%s AND user_id=%s
                AND exchange_connection_id=%s AND trading_mode='DEMO'
                AND status IN ('STARTING','RUNNING') FOR UPDATE''', (run_id,user_id,account_id)).fetchone()
            if not run:
                raise ValueError('The Grid session has changed. Refresh the confirmation.')
            rows = connection.execute('''SELECT symbol,cycle_generation,cycle_policy_revision
                FROM grid_run_symbols WHERE run_id=%s
                AND status IN ('STARTING','ENTERING','RUNNING','RESTARTING')
                AND (%s::text IS NULL OR symbol=%s) ORDER BY symbol FOR UPDATE''',
                (run_id,symbol,symbol)).fetchall()
            current = [dict(symbol=row['symbol'],cycleGeneration=str(row['cycle_generation']),
                            policyRevision=row['cycle_policy_revision']) for row in rows]
            if not current or current != payload['request']['targets']:
                raise ValueError('The cycle or cycle policy has changed. Refresh the confirmation.')
            applied = []
            for row in rows:
                updated = connection.execute('''UPDATE grid_run_symbols
                    SET cycle_policy_revision=cycle_policy_revision+1
                    WHERE run_id=%s AND symbol=%s RETURNING cycle_policy_revision''',
                    (run_id,row['symbol'])).fetchone()
                applied.append(dict(symbol=row['symbol'],cycleGeneration=str(row['cycle_generation']),
                                    policyRevision=updated['cycle_policy_revision']))
            payload = {**payload,'symbols':[row['symbol'] for row in rows],'appliedTargets':applied}
            row = connection.execute('''INSERT INTO grid_commands
                (user_id,exchange_connection_id,run_id,command,symbol,cycle_request_id,cycle_request_payload)
                VALUES (%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (user_id,exchange_connection_id,cycle_request_id)
                    WHERE cycle_request_id IS NOT NULL
                DO UPDATE SET cycle_request_id=EXCLUDED.cycle_request_id
                    WHERE grid_commands.cycle_request_payload->'request'=EXCLUDED.cycle_request_payload->'request'
                RETURNING *''', (user_id,account_id,run_id,command,symbol,request_id,Jsonb(payload))).fetchone()
        if not row:
            raise ValueError('This operation identifier already belongs to a different cycle change.')
        return row

    def apply_cycle_policy_request(self, command: dict, enabled: bool) -> list[str]:
        """Apply a Demo reservation to its original target set, all or nothing."""
        saved = command.get('cycle_request_payload') or {}
        targets = saved.get('appliedTargets')
        if not targets:
            raise ValueError('The command has no confirmed generation. Refresh the cycle confirmation.')
        with self.database.connect() as connection:
            run = connection.execute('''SELECT id FROM grid_runs WHERE id=%s AND user_id=%s
                AND exchange_connection_id=%s AND trading_mode='DEMO'
                AND status IN ('STARTING','RUNNING') FOR UPDATE''',
                (command['run_id'],command['user_id'],command['exchange_connection_id'])).fetchone()
            if not run:
                raise ValueError('The Grid session has changed. Refresh the confirmation.')
            symbols = [row['symbol'] for row in targets]
            rows = connection.execute('''SELECT symbol,status,cycle_generation,cycle_policy_revision
                FROM grid_run_symbols WHERE run_id=%s AND symbol=ANY(%s) ORDER BY symbol FOR UPDATE''',
                (command['run_id'],symbols)).fetchall()
            current = [dict(symbol=row['symbol'],cycleGeneration=str(row['cycle_generation']),
                            policyRevision=row['cycle_policy_revision']) for row in rows]
            if (current != targets or any(row['status'] not in {'STARTING','ENTERING','RUNNING','RESTARTING'} for row in rows)):
                raise ValueError('The cycle or cycle policy has changed. The command was not applied; refresh the confirmation.')
            connection.execute('''UPDATE grid_run_symbols SET stop_after_cycle=%s,updated_at=now()
                WHERE run_id=%s AND symbol=ANY(%s)''', (enabled,command['run_id'],symbols))
        return symbols

    # ---- Demo UPDATE_PROTECTION durable identity ---------------------------
    # Transport identity/admission only. The legacy Live enqueue(..., 'UPDATE_PROTECTION')
    # and the worker's native TP/SL engine are unchanged; prices are never recalculated here.
    # New Demo intents are admitted only while the run is active WITHOUT a stop intent
    # (STOPPING/stop_requested is never admissible) and the coin is in a live position state.
    PROTECTION_RUN_STATUSES = ['STARTING', 'RUNNING']
    PROTECTION_SYMBOL_STATUSES = ['ENTERING', 'RUNNING', 'POSITION_ONLY']
    PROTECTION_TERMINAL_SYMBOL_STATUSES = ['STOPPED', 'STOPPED_BY_SL', 'ERROR']
    PROTECTION_COMPETING_SYMBOL_COMMANDS = ['UPDATE_PROTECTION', 'STOP_SYMBOL', 'KEEP_POSITION',
                                            'CLOSE_POSITION', 'RESTART_SYMBOL']
    # Exact-ID durable dispositions of an identity that was never bound to an executable command.
    PROTECTION_SEALED = 'SEALED'    # explicit user cancel after an unconfirmed send
    PROTECTION_REFUSED = 'REFUSED'  # server refused this identity before admission
    # Runtime metadata kept in the same nullable JSON but OUTSIDE the immutable binding:
    #   sealed/disposition — non-executable tombstone of an identity that was never admitted;
    #   native            — worker lifecycle of an admitted command: {"state": "ENTERED"|"UNCONFIRMED"|
    #                       "NOT_SENT", "attempts": n}. ENTERED is committed BEFORE the native TP/SL engine
    #                       (and any native client) is entered, so a later failure can never be relabelled
    #                       as "nothing sent".
    PROTECTION_METADATA_KEYS = frozenset({'sealed', 'disposition', 'native'})
    PROTECTION_NATIVE_ENTERED = 'ENTERED'
    PROTECTION_NATIVE_UNCONFIRMED = 'UNCONFIRMED'
    PROTECTION_NATIVE_NOT_SENT = 'NOT_SENT'
    PROTECTION_SEALED_TEXT = ('The TP/SL change send was cancelled: the server had not accepted it, so it will no longer be accepted. No exchange actions were performed for it.')
    PROTECTION_UNCONFIRMED_TEXT = 'The original TP/SL change is not confirmed. No exchange actions were performed.'
    PROTECTION_UNCONFIRMED_ENTERED_TEXT = ('The original TP/SL change is not confirmed; the exchange result of the earlier send is not confirmed.')
    # cross-run correction: the hold belongs to the coin on this Demo account and outlives the
    # original's Grid session (stopping a run is not proof that the request cannot arrive later).
    PROTECTION_NATIVE_UNCONFIRMED_TEXT = ('The exchange result of the TP/SL change is not confirmed: the request may have reached the exchange. It is not sent again; new TP/SL changes and new entries on this coin on this Demo account are blocked until the position is checked on the exchange, including after the Grid session ends. Stopping and closing remain available.')
    PROTECTION_HOLD_TEXT = ('The previous TP/SL change for this coin on this Demo account is not confirmed by the exchange and may have been applied, even if its Grid session has ended. A new TP/SL change is blocked until the position is checked on the exchange; stopping and closing remain available.')

    def native_protection_uncertainty(self, user_id: str, account_id: str, symbol: str) -> dict | None:
        """read-only shared Demo user+account+symbol uncertainty guard (see grid_protection_admission)."""
        from .grid_protection_admission import account_uncertainty
        with self.database.connect() as connection:
            return account_uncertainty(connection, user_id, account_id, [symbol])

    @staticmethod
    def protection_price_text(value: Any) -> str:
        """Canonical decimal text used only to compare bound prices.

        Exact: Decimal(str) parsing and 'f' formatting of the parsed value never use the ambient
        context precision (Decimal.normalize() does and would round beyond 28 significant digits).
        Only fractional trailing zeros are trimmed; integer zeros are kept ('100' stays '100')."""
        try:
            number = Decimal(str(value).strip())
        except ArithmeticError as exc:
            raise ValueError('Invalid TP/SL price.') from exc
        if not number.is_finite() or number < 0:
            raise ValueError('Invalid TP/SL price.')
        if number == 0:
            return '0'
        text = format(number, 'f')
        if '.' in text:
            text = text.rstrip('0').rstrip('.')
        return text

    @classmethod
    def protection_current_text(cls, value: Any) -> str:
        """Canonical native current TP/SL: '' = none. The quote itself treats '' and 0 as none
        (`current or ZERO`), so both canonicalise to ''; other values keep exact decimal value."""
        if value is None or str(value).strip() == '':
            return ''
        text = cls.protection_price_text(value)
        return '' if text == '0' else text

    @classmethod
    def protection_request_binding(cls, account_id: str, run_id: str, symbol: str, generation: str,
                                   changes: dict[str, Any], reviewed_current: dict[str, str]) -> dict:
        allowed = {'takeProfit', 'stopLoss'}
        present = {key: value for key, value in (changes or {}).items() if value is not None}
        if not present or not set(present) <= allowed:
            raise ValueError('The TP/SL change contains no confirmed values.')
        return dict(
            accountId=str(account_id), runId=str(run_id), symbol=str(symbol), cycleGeneration=str(generation),
            changes={key: cls.protection_price_text(value) for key, value in sorted(present.items())},
            reviewedCurrent=dict(takeProfit=cls.protection_current_text(reviewed_current.get('takeProfit')),
                                 stopLoss=cls.protection_current_text(reviewed_current.get('stopLoss'))),
        )

    @classmethod
    def protection_binding_of(cls, row: dict | None) -> dict | None:
        saved = (row or {}).get('protection_request_payload')
        if not isinstance(saved, dict):
            return None
        return {key: value for key, value in saved.items() if key not in cls.PROTECTION_METADATA_KEYS}

    @staticmethod
    def protection_disposition_of(row: dict | None) -> str | None:
        """SEALED/REFUSED for a non-executable tombstone of the identity, None for a real command."""
        saved = (row or {}).get('protection_request_payload')
        if not isinstance(saved, dict) or not saved.get('sealed'):
            return None
        return str(saved.get('disposition') or 'SEALED')

    @classmethod
    def protection_native_state(cls, row: dict | None) -> str | None:
        saved = (row or {}).get('protection_request_payload')
        native = saved.get('native') if isinstance(saved, dict) else None
        return str(native.get('state')) if isinstance(native, dict) and native.get('state') else None

    @classmethod
    def protection_native_outcome(cls, row: dict | None) -> str | None:
        """For an ADMITTED command that ended in ERROR: NOT_SENT only with the explicit durable proof that
        the native engine was never entered; any other ERROR (incl. missing metadata) is UNCONFIRMED.
        None for tombstones and for non-ERROR commands (their status is authoritative)."""
        if not row or row.get('status') != 'ERROR' or cls.protection_disposition_of(row) is not None:
            return None
        if cls.protection_native_state(row) == cls.PROTECTION_NATIVE_NOT_SENT:
            return cls.PROTECTION_NATIVE_NOT_SENT
        return cls.PROTECTION_NATIVE_UNCONFIRMED

    def protection_request(self, user_id: str, account_id: str, request_id: str) -> dict | None:
        """Read-only lookup of the original Demo request, scoped to user + selected account.

        Works after the run became terminal; never enqueues, locks or opens a native client."""
        with self.database.connect() as connection:
            return connection.execute("""SELECT g.*, r.status AS run_status FROM grid_commands g
                JOIN grid_runs r ON r.id=g.run_id
                JOIN exchange_connections a ON a.id=r.exchange_connection_id
                WHERE g.user_id=%s AND r.user_id=%s AND a.user_id=%s
                  AND g.exchange_connection_id=%s AND r.exchange_connection_id=%s
                  AND r.trading_mode='DEMO' AND a.trading_mode='DEMO'
                  AND g.protection_request_id=%s AND g.command='UPDATE_PROTECTION'""",
                (user_id, user_id, user_id, account_id, account_id, request_id)).fetchone()

    def protection_request_owner(self, user_id: str, request_id: str) -> dict | None:
        """Any binding of this identity for this user (any account), for replay/conflict checks."""
        with self.database.connect() as connection:
            return connection.execute("""SELECT * FROM grid_commands
                WHERE user_id=%s AND protection_request_id=%s""", (user_id, request_id)).fetchone()

    @staticmethod
    def _protection_identity_lock(connection, user_id: str, request_id: str) -> None:
        connection.execute('SELECT pg_advisory_xact_lock(hashtext(%s))',
                           (f'protection-request:{user_id}:{request_id}',))

    def _existing_protection_request(self, connection, user_id: str, request_id: str, binding: dict) -> dict | None:
        existing = connection.execute("""SELECT * FROM grid_commands
            WHERE user_id=%s AND protection_request_id=%s""", (user_id, request_id)).fetchone()
        if existing and (existing['command'] != 'UPDATE_PROTECTION'
                         or self.protection_binding_of(existing) != binding):
            raise ProtectionRequestConflict('This TP/SL change is already bound to other values. Review the TP/SL again.')
        return existing

    def enqueue_protection_request(self, user_id: str, request_id: str, binding: dict,
                                   take_profit: Any, stop_loss: Any) -> dict:
        """Bind one identity to exactly one UPDATE_PROTECTION command, atomically.

        The caller holds the shared run advisory lock (`wait_grid_run_lock`, the same lock the
        worker needs to execute any command of this run) from BEFORE its fresh server quote until
        this transaction commits, so no competing command can execute between that quote and this
        admission. A replay of the same identity and binding returns the original row (also a
        tombstone); a different binding raises ProtectionRequestConflict. A distinct identity is
        refused while the target has a pending competing command, so two intents never enqueue
        two native changes; a completed earlier change is visible to the fresh quote instead."""
        account_id, run_id, symbol = binding['accountId'], binding['runId'], binding['symbol']
        with self.database.connect() as connection:
            self._protection_identity_lock(connection, user_id, request_id)
            existing = self._existing_protection_request(connection, user_id, request_id, binding)
            if existing:
                return existing
            run = connection.execute("""SELECT id FROM grid_runs WHERE id=%s AND user_id=%s
                AND exchange_connection_id=%s AND trading_mode='DEMO' AND status=ANY(%s)
                AND NOT stop_requested FOR UPDATE""",
                (run_id, user_id, account_id, self.PROTECTION_RUN_STATUSES)).fetchone()
            if not run:
                raise ValueError('The Grid session changed or is stopping. Review the TP/SL again.')
            # Row lock on the exact target serializes distinct identities for the same coin.
            target = connection.execute("""SELECT symbol FROM grid_run_symbols WHERE run_id=%s AND symbol=%s
                AND cycle_generation=%s AND status=ANY(%s) FOR UPDATE""",
                (run_id, symbol, binding['cycleGeneration'], self.PROTECTION_SYMBOL_STATUSES)).fetchone()
            if not target:
                raise ValueError('The cycle changed or the coin is stopping. Review the TP/SL again.')
            # Durable native-uncertainty hold of the NATIVE INSTRUMENT (user + Demo account + coin, any
            # run, any generation, also after the original's run ended): an admitted Demo TP/SL change that
            # ended in ERROR without explicit NOT_SENT proof may still be (or become) applied natively, so
            # no second financial TP/SL intent is admitted for this instrument. Run status is never a
            # release. In-flight originals are refused by the pending-competitor check below (unchanged
            # message). Stop/close commands use other paths and are not affected; lifted only when that
            # original itself is resolved (DONE) or has the explicit NOT_SENT proof.
            from .grid_protection_admission import account_uncertainty
            if account_uncertainty(connection, user_id, account_id, [symbol], include_in_flight=False):
                raise ValueError(self.PROTECTION_HOLD_TEXT)
            pending = connection.execute("""SELECT g.id FROM grid_commands g JOIN grid_runs r ON r.id=g.run_id
                WHERE r.user_id=%s AND r.exchange_connection_id=%s AND g.status IN ('PENDING','PROCESSING')
                  AND ((g.symbol=%s AND g.command=ANY(%s)) OR (g.run_id=%s AND g.command='STOP_ALL'))
                LIMIT 1""", (user_id, account_id, symbol, self.PROTECTION_COMPETING_SYMBOL_COMMANDS, run_id)).fetchone()
            if pending:
                raise ValueError('Wait for the previous operation on this coin to finish.')
            command_id = self.enqueue(user_id, run_id, 'UPDATE_PROTECTION', symbol=symbol,
                                      take_profit=take_profit, stop_loss=stop_loss,
                                      exchange_connection_id=account_id, connection=connection)
            return connection.execute("""UPDATE grid_commands SET protection_request_id=%s,
                protection_request_payload=%s WHERE id=%s RETURNING *""",
                (request_id, Jsonb(binding), command_id)).fetchone()

    def _tombstone_protection_request(self, user_id: str, request_id: str, binding: dict,
                                      disposition: str, text: str) -> dict:
        """Return the original command if the identity is already bound; otherwise durably bind the
        identity to a non-executable row (status ERROR, never claimed by the worker, no native
        client). A late copy of the original then replays this row and can never be admitted."""
        with self.database.connect() as connection:
            self._protection_identity_lock(connection, user_id, request_id)
            existing = self._existing_protection_request(connection, user_id, request_id, binding)
            if existing:
                return existing
            run = connection.execute("""SELECT id FROM grid_runs WHERE id=%s AND user_id=%s
                AND exchange_connection_id=%s AND trading_mode='DEMO'""",
                (binding['runId'], user_id, binding['accountId'])).fetchone()
            if not run:
                raise ValueError('Grid session not found on the selected Demo account.')
            return connection.execute("""INSERT INTO grid_commands
                (user_id, exchange_connection_id, run_id, command, symbol, status, error_text,
                 processed_at, protection_request_id, protection_request_payload)
                VALUES (%s,%s,%s,'UPDATE_PROTECTION',%s,'ERROR',%s,now(),%s,%s) RETURNING *""",
                (user_id, binding['accountId'], binding['runId'], binding['symbol'], text, request_id,
                 Jsonb({**binding, 'sealed': True, 'disposition': disposition}))).fetchone()

    def seal_protection_request(self, user_id: str, request_id: str, binding: dict) -> dict:
        """Explicit user action after an unconfirmed send: return the original command if it
        exists (an accepted change is never cancelled here), otherwise reserve the identity as
        not applied so a late copy of the original request can never enqueue a native change."""
        return self._tombstone_protection_request(user_id, request_id, binding, self.PROTECTION_SEALED,
                                                  self.PROTECTION_SEALED_TEXT)

    def refuse_protection_request(self, user_id: str, request_id: str, binding: dict, text: str) -> dict:
        """Durable exact-ID NOT_ACCEPTED proof for a refused Demo identity (or its original command,
        if a concurrent copy of the same identity was admitted first). Never enqueues anything."""
        return self._tombstone_protection_request(user_id, request_id, binding, self.PROTECTION_REFUSED,
                                                  str(text or 'TP/SL change not accepted. Review the TP/SL again.'))

    def validate_protection_request(self, command: dict) -> None:
        """Worker admission (called under the existing run lock, before any native client).

        The original Demo command must still target its bound account/run/symbol/generation
        with its bound prices, the run must have no stop intent, and no competing command for
        the coin may have run since this command was admitted (the reviewed protection would be
        stale); otherwise nothing is sent to the exchange. An earlier attempt (claimed PROCESSING, or the
        durable native ENTERED/UNCONFIRMED marker, which survives a PROCESSING->PENDING lock release) may
        already have native effects: its refusal text never claims that nothing was sent."""
        with self.database.connect() as connection:
            saved = connection.execute("""SELECT g.* FROM grid_commands g
                JOIN grid_runs r ON r.id=g.run_id
                JOIN exchange_connections a ON a.id=r.exchange_connection_id
                WHERE g.id=%s AND g.user_id=%s AND g.exchange_connection_id=%s AND g.run_id=%s
                  AND g.protection_request_id=%s AND g.command='UPDATE_PROTECTION'
                  AND r.user_id=g.user_id AND r.exchange_connection_id=g.exchange_connection_id
                  AND a.user_id=g.user_id AND r.trading_mode='DEMO' AND a.trading_mode='DEMO'""",
                (command['id'], command['user_id'], command.get('exchange_connection_id'), command['run_id'],
                 command['protection_request_id'])).fetchone()
            processing = (command.get('status') == 'PROCESSING'
                          or self.protection_native_state(saved) in {self.PROTECTION_NATIVE_ENTERED,
                                                                     self.PROTECTION_NATIVE_UNCONFIRMED})
            unconfirmed = self.PROTECTION_UNCONFIRMED_ENTERED_TEXT if processing else self.PROTECTION_UNCONFIRMED_TEXT
            binding = self.protection_binding_of(saved)
            if (not saved or not binding or self.protection_disposition_of(saved)
                    or binding.get('accountId') != str(saved['exchange_connection_id'])
                    or binding.get('runId') != str(saved['run_id']) or binding.get('symbol') != saved['symbol']):
                raise ValueError(unconfirmed)
            bound_prices = {key: self.protection_price_text(saved[column])
                            for key, column in (('takeProfit', 'take_profit_price'), ('stopLoss', 'stop_loss_price'))
                            if saved.get(column) is not None}
            if bound_prices != binding.get('changes'):
                raise ValueError(unconfirmed)
            uncertain = ('the exchange result of the earlier send is not confirmed.' if processing
                         else 'no exchange actions were performed.')
            run = connection.execute("""SELECT status, stop_requested FROM grid_runs WHERE id=%s""",
                                     (saved['run_id'],)).fetchone()
            if not run or run['status'] not in self.PROTECTION_RUN_STATUSES or run['stop_requested']:
                raise ValueError('The Grid session is stopping or has ended. The TP/SL change was not applied; ' + uncertain)
            row = connection.execute("""SELECT status, cycle_generation FROM grid_run_symbols
                WHERE run_id=%s AND symbol=%s""", (saved['run_id'], saved['symbol'])).fetchone()
            if not row or str(row['cycle_generation']) != binding.get('cycleGeneration'):
                raise ValueError('The cycle changed after the TP/SL change was sent. The command was not applied'
                                 + (' to the new cycle; ' if processing else '; ') + uncertain)
            if row['status'] not in self.PROTECTION_SYMBOL_STATUSES:
                raise ValueError('The coin is stopping or restarting. The TP/SL change was not applied; ' + uncertain)
            # Reviewed protection drift: another (non-tombstone) command for this coin ran or is running
            # since this one was admitted, so the reviewed current TP/SL may no longer be the native one.
            drift = connection.execute("""SELECT id FROM grid_commands
                WHERE id<>%s AND run_id=%s
                  AND ((symbol=%s AND command=ANY(%s)) OR command='STOP_ALL')
                  AND NOT COALESCE((protection_request_payload->>'sealed')::boolean, false)
                  AND (status='PROCESSING' OR (processed_at IS NOT NULL AND processed_at>=%s))
                LIMIT 1""",
                (saved['id'], saved['run_id'], saved['symbol'], self.PROTECTION_COMPETING_SYMBOL_COMMANDS,
                 saved['created_at'])).fetchone()
            if drift:
                raise ValueError('The position protection was changed by another operation after confirmation. The TP/SL change was not applied; ' + uncertain + ' Review the TP/SL again.')

    def enter_protection_native(self, command: dict) -> None:
        """Durably mark (and COMMIT) that this Demo identity command is about to enter the existing native
        TP/SL engine. Called by the worker under the run lock, after validate_protection_request and before
        any native client is opened. Metadata only: no price, binding or native state is changed."""
        with self.database.connect() as connection:
            row = connection.execute("""UPDATE grid_commands SET protection_request_payload =
                    protection_request_payload || jsonb_build_object('native', jsonb_build_object(
                        'state', %s::text,
                        'attempts', COALESCE((protection_request_payload->'native'->>'attempts')::int, 0) + 1))
                WHERE id=%s AND command='UPDATE_PROTECTION' AND protection_request_id IS NOT NULL
                  AND status='PROCESSING'
                  AND NOT COALESCE((protection_request_payload->>'sealed')::boolean, false)
                RETURNING id""", (self.PROTECTION_NATIVE_ENTERED, command['id'])).fetchone()
        if not row:
            raise ValueError('The TP/SL change command is no longer running. No exchange actions were started for this attempt.')

    def finish_protection_request_error(self, command: dict, text: str) -> str:
        """Terminal ERROR of an admitted Demo identity command, atomically with its native outcome.

        NOT_SENT only when this command never entered the native engine (no ENTERED/UNCONFIRMED marker and
        not claimed as an earlier PROCESSING attempt). Otherwise UNCONFIRMED: an exception after engine entry
        (lost response, a later sub-step rejected, verification failed, ...) is never proof that earlier
        native sub-steps had no effect. Never replays, never queues another command. Returns the stored text."""
        with self.database.connect() as connection:
            row = connection.execute("""SELECT * FROM grid_commands WHERE id=%s FOR UPDATE""",
                                     (command['id'],)).fetchone()
            entered = (command.get('status') == 'PROCESSING'
                       or self.protection_native_state(row) in {self.PROTECTION_NATIVE_ENTERED,
                                                                self.PROTECTION_NATIVE_UNCONFIRMED})
            outcome = self.PROTECTION_NATIVE_UNCONFIRMED if entered else self.PROTECTION_NATIVE_NOT_SENT
            message = str(text or 'TP/SL change not applied.')
            if entered and 'not confirm' not in message:
                message = f'{message} {self.PROTECTION_NATIVE_UNCONFIRMED_TEXT}'
            previous = ((row or {}).get('protection_request_payload') or {}).get('native') or {}
            native = {**(previous if isinstance(previous, dict) else {}), 'state': outcome}
            connection.execute("""UPDATE grid_commands SET status='ERROR', error_text=%s, processed_at=now(),
                    protection_request_payload = COALESCE(protection_request_payload, '{}'::jsonb)
                        || jsonb_build_object('native', %s::jsonb)
                WHERE id=%s""", (message, Jsonb(native), command['id']))
        return message

    def command_for_user(self, user_id: str, command_id: int) -> dict[str, Any] | None:
        with self.database.connect() as connection:
            return connection.execute(
                """
                SELECT id, command, symbol, exchange_order_id, exchange_connection_id, margin_mode,
                       calculator_order_id,
                       status, error_text,
                       created_at, processed_at
                FROM grid_commands
                WHERE id = %s AND user_id = %s
                """,
                (command_id, user_id),
            ).fetchone()

    def run_view(self, run_id: str) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
        with self.database.connect() as connection:
            run = connection.execute("SELECT * FROM grid_runs WHERE id = %s", (run_id,)).fetchone()
            symbols = connection.execute(
                """
                SELECT current.*,
                       (SELECT to_jsonb(a) || jsonb_build_object(
                          'amount_usdt', CASE WHEN a.status='CONFIRMED' THEN a.amount_usdt ELSE 0 END
                            + COALESCE((SELECT sum(b.amount_usdt) FROM grid_budget_margin_rebalances b
                              WHERE b.run_id=a.run_id AND b.symbol=a.symbol AND b.cycle_number=a.cycle_number
                                AND b.status='CONFIRMED' AND b.amount_usdt>=0),0),
                          'status', COALESCE((SELECT b.status FROM grid_budget_margin_rebalances b
                            WHERE b.run_id=a.run_id AND b.symbol=a.symbol AND b.cycle_number=a.cycle_number
                              AND b.status IN ('SUBMITTING','UNCERTAIN','REJECTED') ORDER BY b.id DESC LIMIT 1), a.status))
                        FROM grid_budget_margin_allocations a
                        WHERE a.run_id=current.run_id AND a.symbol=current.symbol
                          AND a.cycle_number=current.cycle_number) AS budget_margin_allocation,
                       COALESCE((SELECT sum(m.amount_usdt) FROM grid_auto_margin_transfers m
                         WHERE m.run_id=current.run_id AND m.symbol=current.symbol
                           AND m.cycle_number=current.cycle_number AND m.status IN ('ACCEPTED','CONFIRMED')),0)
                         AS auto_margin_added_usdt,
                       EXISTS(SELECT 1 FROM grid_auto_margin_transfers m
                         WHERE m.run_id=current.run_id AND m.symbol=current.symbol
                           AND m.cycle_number=current.cycle_number AND m.status IN ('SUBMITTING','UNCERTAIN'))
                         AS auto_margin_unconfirmed,
                       COALESCE((
                           SELECT SUM(margin_command.amount_usdt)
                           FROM grid_commands AS margin_command
                           WHERE margin_command.run_id = current.run_id
                             AND margin_command.symbol = current.symbol
                             AND margin_command.command = 'ADD_MARGIN'
                             AND margin_command.status = 'DONE'
                             AND margin_command.processed_at >= current.started_at
                       ), 0) AS manual_margin_added_usdt,
                       COALESCE((SELECT sum((x.quote->>'marginUsdt')::numeric)
                         FROM grid_extra_buy_batches x WHERE x.run_id=current.run_id
                           AND x.symbol=current.symbol AND x.cycle_generation=current.cycle_generation
                           AND x.margin_confirmed),0) AS extra_buy_margin_added_usdt,
                       COALESCE((SELECT sum((x.proof->'quote'->>'marginUsdt')::numeric)
                         FROM grid_restorations x WHERE x.run_id=current.run_id AND x.symbol=current.symbol
                           AND x.cycle_generation=current.cycle_generation AND x.margin_confirmed),0)
                         AS restoration_margin_added_usdt,
                       COALESCE((SELECT sum((j.proof->'marginProtection'->'quote'->>'marginUsdt')::numeric)
                         FROM grid_sell_reseeds j WHERE j.run_id=current.run_id
                           AND j.symbol=current.symbol AND j.cycle_generation=current.cycle_generation
                           AND j.proof->'marginProtection'->>'confirmed'='true'),0)
                         AS reseed_margin_added_usdt,
                       (EXISTS(SELECT 1 FROM grid_extra_buy_batches x
                         WHERE x.run_id=current.run_id AND x.symbol=current.symbol
                           AND x.cycle_generation=current.cycle_generation
                           AND x.margin_sent_ms IS NOT NULL AND NOT x.margin_confirmed AND x.status<>'ABORTED')
                        OR EXISTS(SELECT 1 FROM grid_sell_reseeds j
                         WHERE j.run_id=current.run_id AND j.symbol=current.symbol
                           AND j.cycle_generation=current.cycle_generation
                           AND j.status IN ('MARGIN_SUBMITTING','MARGIN_ACCEPTED'))
                        OR EXISTS(SELECT 1 FROM grid_restorations j
                         WHERE j.run_id=current.run_id AND j.symbol=current.symbol
                           AND j.cycle_generation=current.cycle_generation AND NOT j.margin_confirmed
                           AND j.status IN ('MARGIN_SUBMITTING','MARGIN_ACCEPTED','UNCERTAIN')))
                         AS feature_margin_unconfirmed,
                       COALESCE((SELECT jsonb_agg(jsonb_build_object(
                           'cancelId',j.id,'status',j.status,'side',j.side,
                           'quantity',j.quantity::text,'nativeOrderId',j.native_order_id,
                           'message',j.message,'createdAt',j.created_at,'proof',j.proof)
                           ORDER BY j.created_at DESC,j.id)
                         FROM grid_order_cancellations j
                         WHERE j.run_id=current.run_id AND j.symbol=current.symbol
                           AND j.cycle_generation=current.cycle_generation
                           AND j.status<>'QUOTED'), '[]'::jsonb) AS order_cancellation_history,
                       (SELECT jsonb_build_object('batchId',x.id,'status',x.status,'message',x.message)
                         FROM grid_extra_buy_batches x WHERE x.run_id=current.run_id
                           AND x.symbol=current.symbol AND x.cycle_generation=current.cycle_generation
                           AND x.status<>'QUOTED' ORDER BY x.created_at DESC LIMIT 1) AS extra_buy_latest,
                       COALESCE((SELECT jsonb_agg(jsonb_build_object(
                           'id', h.id, 'kind', h.kind, 'amount_usdt', h.amount_usdt::text,
                           'status', h.status, 'occurred_at', h.occurred_at)
                           ORDER BY h.occurred_at, h.kind, h.id)
                         FROM (
                           SELECT m.id::text, 'MANUAL' AS kind, m.amount_usdt,
                                  'DONE' AS status, m.processed_at AS occurred_at
                           FROM grid_commands m
                           WHERE m.run_id=current.run_id AND m.symbol=current.symbol
                             AND m.command='ADD_MARGIN' AND m.status='DONE'
                             AND m.processed_at >= current.started_at
                           UNION ALL
                           SELECT m.id::text, 'AUTO_PROTECTION' AS kind, m.amount_usdt,
                                  m.status, m.updated_at AS occurred_at
                           FROM grid_auto_margin_transfers m
                           WHERE m.run_id=current.run_id AND m.symbol=current.symbol
                             AND m.cycle_number=current.cycle_number
                             AND m.status IN ('ACCEPTED','CONFIRMED')
                           UNION ALL
                           SELECT m.id::text, 'RESTORATION' AS kind, (m.proof->'quote'->>'marginUsdt')::numeric,
                                  'CONFIRMED' AS status, m.updated_at AS occurred_at
                           FROM grid_restorations m WHERE m.run_id=current.run_id AND m.symbol=current.symbol
                             AND m.cycle_generation=current.cycle_generation AND m.margin_confirmed
                             AND (m.proof->'quote'->>'marginUsdt')::numeric > 0
                         ) h), '[]'::jsonb) AS margin_transfer_history,
                       NOT EXISTS (
                           SELECT 1 FROM grid_orders AS cells
                           WHERE cells.run_id = current.run_id
                             AND cells.symbol = current.symbol
                             AND cells.cycle_number = current.cycle_number
                             AND cells.role = 'CELL_SELL'
                             AND cells.closed_pnl_usdt IS NULL
                             AND cells.status IN (
                                 'FILLED', 'FILLED_PNL_PENDING',
                                 'FILLED_NET_UNCONFIRMED'
                             )
                       ) AS grid_profit_confirmed
                FROM grid_run_symbols AS current
                WHERE current.run_id = %s
                ORDER BY current.symbol
                """,
                (run_id,),
            ).fetchall()
            orders = connection.execute(
                "SELECT * FROM grid_orders WHERE run_id = %s ORDER BY symbol, created_at", (run_id,),
            ).fetchall()
        return run, list(symbols), list(orders)

    def reconcile_closed_pnl_facts(self, user_id: str, account_id: str, rows: list[dict]) -> int:
        """Correct exact, fully filled close facts in their original account/cycle.

        Missing or partial exchange facts do not erase a confirmed value. This
        changes persisted history only and never sends an exchange command.
        """
        facts = {}
        for row in rows:
            if not row.get("orderId") or not row.get("symbol") or row.get("closedPnl") in (None, ""):
                continue
            try:
                pnl = Decimal(str(row["closedPnl"]))
                qty = Decimal(str(row.get("closedSize") or row.get("qty") or "0"))
            except (InvalidOperation, ValueError):
                continue
            if not pnl.is_finite() or not qty.is_finite() or qty <= 0:
                continue
            facts[(str(row["symbol"]), str(row["orderId"]))] = {
                "symbol": str(row["symbol"]), "order_id": str(row["orderId"]),
                "pnl": str(pnl), "quantity": str(qty),
            }
        if not facts:
            return 0
        with self.database.connect() as connection:
            changed = connection.execute(
                """
                UPDATE grid_orders AS o
                SET closed_pnl_usdt = f.pnl, status = 'FILLED', updated_at = now()
                FROM grid_runs AS r,
                     jsonb_to_recordset(%s) AS f(symbol text, order_id text, pnl numeric, quantity numeric)
                WHERE r.id = o.run_id AND r.user_id = %s AND r.exchange_connection_id = %s
                  AND o.exchange_order_id = f.order_id AND o.symbol = f.symbol
                  AND o.role IN ('CELL_SELL', 'FINAL_CLOSE') AND o.status LIKE 'FILLED%%'
                  AND o.quantity = f.quantity AND o.closed_pnl_usdt IS DISTINCT FROM f.pnl
                RETURNING o.run_id, o.symbol, o.cycle_number, o.role
                """, (Jsonb(list(facts.values())), user_id, account_id),
            ).fetchall()
            for run_id, symbol, cycle in {(x["run_id"], x["symbol"], x["cycle_number"]) for x in changed}:
                totals = connection.execute(
                    """
                    SELECT COALESCE(sum(closed_pnl_usdt) FILTER (WHERE role = 'CELL_SELL'), 0) AS cells,
                           CASE WHEN count(*) FILTER (WHERE role = 'FINAL_CLOSE' AND closed_pnl_usdt IS NULL) = 0
                                THEN sum(closed_pnl_usdt) FILTER (WHERE role = 'FINAL_CLOSE') END AS final,
                           count(*) FILTER (WHERE role = 'FINAL_CLOSE') AS final_count
                    FROM grid_orders WHERE run_id = %s AND symbol = %s AND cycle_number = %s
                      AND role IN ('CELL_SELL', 'FINAL_CLOSE') AND status LIKE 'FILLED%%'
                    """, (run_id, symbol, cycle),
                ).fetchone()
                for table in ("grid_completed_cycles", "grid_run_symbols"):
                    # Table names are fixed constants; each write stays on the
                    # original cycle and never overwrites a restarted cycle.
                    connection.execute(
                        f"UPDATE {table} SET grid_profit_usdt = %s, "
                        "final_close_pnl_usdt = CASE WHEN %s > 0 THEN %s ELSE final_close_pnl_usdt END, "
                        "updated_at = now() WHERE run_id = %s AND symbol = %s AND cycle_number = %s",
                        (totals["cells"], totals["final_count"], totals["final"], run_id, symbol, cycle),
                    )
        return len(changed)

    def history(
        self, user_id: str, exchange_connection_id: str, limit: int = 100,
    ) -> list[dict[str, Any]]:
        with self.database.connect() as connection:
            rows = list(connection.execute(
                """
                SELECT history.*, r.trading_mode, r.started_at AS run_started_at,
                       NOT EXISTS (
                           SELECT 1 FROM grid_orders AS cells
                           WHERE cells.run_id = history.run_id
                             AND cells.symbol = history.symbol
                             AND cells.cycle_number = history.cycle_number
                             AND cells.role = 'CELL_SELL'
                             AND cells.closed_pnl_usdt IS NULL
                             AND cells.status IN (
                                 'FILLED', 'FILLED_PNL_PENDING',
                                 'FILLED_NET_UNCONFIRMED'
                             )
                       ) AS grid_profit_confirmed,
                       execution.quantity AS final_close_quantity,
                       execution.price AS final_close_price,
                       closing_orders.exchange_order_ids AS closing_order_ids
                FROM (
                    SELECT completed.run_id, completed.symbol, completed.status,
                           completed.cycle_number, completed.completed_cells,
                           completed.grid_profit_usdt, completed.final_close_order_id,
                           completed.final_close_pnl_usdt, completed.close_method,
                           NULL::text AS error_text, completed.started_at,
                           completed.stopped_at, completed.updated_at,
                           completed.plan_snapshot->>'sell_strategy' AS sell_strategy,
                           completed.plan_snapshot->>'cycle_generation' AS cycle_generation,
                           (completed.plan_snapshot->>'cycle_start_number')::integer AS cycle_start_number
                    FROM grid_completed_cycles AS completed
                    UNION ALL
                    SELECT current.run_id, current.symbol, current.status,
                           current.cycle_number, current.completed_cells,
                           current.grid_profit_usdt, current.final_close_order_id,
                           current.final_close_pnl_usdt, current.close_method,
                           current.error_text, current.started_at,
                           current.stopped_at, current.updated_at, current.sell_strategy, current.cycle_generation::text AS cycle_generation,
                           current.cycle_start_number
                    FROM grid_run_symbols AS current
                    WHERE current.status IN ('STOPPED', 'STOPPED_BY_SL', 'ERROR')
                      AND NOT EXISTS (
                          SELECT 1 FROM grid_completed_cycles AS completed
                          WHERE completed.run_id = current.run_id
                            AND completed.symbol = current.symbol
                            AND completed.cycle_number = current.cycle_number
                      )
                ) AS history
                JOIN grid_runs r ON r.id = history.run_id
                LEFT JOIN LATERAL (
                    SELECT o.quantity, o.price FROM grid_orders o
                    WHERE o.run_id = history.run_id AND o.symbol = history.symbol
                      AND o.cycle_number = history.cycle_number
                      AND o.exchange_order_id = history.final_close_order_id
                      AND o.role = 'FINAL_CLOSE'
                      AND o.status IN ('FILLED', 'FILLED_PNL_PENDING', 'FILLED_NET_UNCONFIRMED')
                    ORDER BY o.created_at DESC LIMIT 1
                ) execution ON true
                LEFT JOIN LATERAL (
                    SELECT ARRAY(
                        SELECT DISTINCT owned.exchange_order_id
                        FROM (
                            SELECT o.exchange_order_id
                            FROM grid_orders o
                            WHERE o.run_id = history.run_id
                              AND o.symbol = history.symbol
                              AND o.cycle_number = history.cycle_number
                              AND o.role IN ('CELL_SELL', 'FINAL_CLOSE')
                              AND o.status IN (
                                  'FILLED', 'FILLED_PNL_PENDING',
                                  'FILLED_NET_UNCONFIRMED'
                              )
                            UNION ALL
                            SELECT history.final_close_order_id
                        ) AS owned
                        WHERE owned.exchange_order_id IS NOT NULL
                    ) AS exchange_order_ids
                ) closing_orders ON true
                WHERE r.user_id = %s
                  AND r.exchange_connection_id = %s
                ORDER BY history.stopped_at DESC NULLS LAST, history.updated_at DESC
                LIMIT %s
                """,
                (user_id, exchange_connection_id, limit),
            ).fetchall())

        from .grid_closing_scope import attach_lifebuoy_closes
        attached=attach_lifebuoy_closes(self.database,user_id,exchange_connection_id,{'symbols':rows})
        return [{**row,'closing_order_ids':sorted(set(row.get('closing_order_ids') or [])
                    | set(row.get('lifebuoy_closed_order_ids') or []))} for row in attached['symbols']]
