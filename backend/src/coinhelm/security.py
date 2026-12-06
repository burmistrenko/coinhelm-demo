from __future__ import annotations

import uuid
import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken

from .config import SecurityConfig


class SecurityService:
    def __init__(self, config: SecurityConfig):
        self._config = config
        self._passwords = PasswordHasher()
        self._dummy_password_hash = self._passwords.hash("CoinHelm timing equalizer 1!")
        self._cipher = Fernet(config.credential_encryption_key)

    def hash_password(self, password: str) -> str:
        return self._passwords.hash(password)

    def verify_password(self, stored_hash: str, password: str) -> bool:
        try:
            return self._passwords.verify(stored_hash, password)
        except (VerifyMismatchError, InvalidHashError):
            return False

    def verify_login_password(self, stored_hash: str | None, password: str) -> bool:
        return self.verify_password(stored_hash or self._dummy_password_hash, password)

    def password_needs_rehash(self, stored_hash: str) -> bool:
        try:
            return self._passwords.check_needs_rehash(stored_hash)
        except InvalidHashError:
            return True

    def issue_access_token(self, user: dict[str, Any]) -> str:
        now = datetime.now(timezone.utc)
        payload = {
            "sub": str(user["id"]),
            "role": str(user["role"]),
            "ver": int(user["auth_version"]),
            "iat": now,
            "exp": now + timedelta(minutes=self._config.access_token_minutes),
            "jti": str(uuid.uuid4()),
        }
        return jwt.encode(payload, self._config.auth_signing_key, algorithm="HS256")

    def decode_access_token(self, token: str) -> dict[str, Any]:
        return jwt.decode(token, self._config.auth_signing_key, algorithms=["HS256"])

    def issue_refresh_token(self) -> str:
        return secrets.token_urlsafe(48)

    @staticmethod
    def hash_refresh_token(token: str) -> bytes:
        return hashlib.sha256(token.encode("utf-8")).digest()

    def refresh_token_expires_at(self) -> datetime:
        return datetime.now(timezone.utc) + timedelta(days=self._config.refresh_token_days)

    def encrypt(self, value: str) -> bytes:
        return self._cipher.encrypt(value.encode("utf-8"))

    def decrypt(self, value: bytes | None) -> str:
        if not value:
            return ""
        try:
            return self._cipher.decrypt(bytes(value)).decode("utf-8")
        except InvalidToken as exc:
            raise RuntimeError("Stored credential cannot be decrypted") from exc


def validate_password(password: str) -> list[str]:
    problems: list[str] = []
    if len(password) < 10:
        problems.append("Password must contain at least 10 characters")
    if not any(char.islower() for char in password):
        problems.append("Password must contain a lowercase letter")
    if not any(char.isupper() for char in password):
        problems.append("Password must contain an uppercase letter")
    if not any(char.isdigit() for char in password):
        problems.append("Password must contain a digit")
    if not any(not char.isalnum() for char in password):
        problems.append("Password must contain a special character")
    if any(char.isspace() for char in password):
        problems.append("Password must not contain whitespace")
    return problems


def masked_secret(value: str) -> str:
    if not value:
        return ""
    if len(value) <= 6:
        return "•" * len(value)
    return f"{value[:3]}{'•' * 6}{value[-3:]}"
