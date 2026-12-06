from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

import psycopg
from psycopg.rows import dict_row

from .config import DatabaseConfig


DATABASE_UNAVAILABLE_MESSAGE = (
    "The CoinHelm service is temporarily unavailable: data could not be retrieved. Please try again later."
)


class Database:
    def __init__(self, config: DatabaseConfig):
        self._config = config

    @contextmanager
    def connect(self) -> Iterator[psycopg.Connection]:
        with psycopg.connect(**self._config.connection_kwargs, row_factory=dict_row) as connection:
            yield connection

    @contextmanager
    def autocommit_connect(self) -> Iterator[psycopg.Connection]:
        """Connection without an implicit transaction: used to
        hold a session advisory lock while the exchange is called."""
        with psycopg.connect(**self._config.connection_kwargs, row_factory=dict_row, autocommit=True) as connection:
            yield connection

    def ready(self) -> bool:
        try:
            with self.connect() as connection:
                return connection.execute("SELECT 1 AS ready").fetchone()["ready"] == 1
        except psycopg.Error:
            return False
