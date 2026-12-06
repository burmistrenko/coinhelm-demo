from __future__ import annotations

import argparse
import getpass

from pydantic import TypeAdapter, ValidationError

from coinhelm.config import load_config
from coinhelm.database import Database
from coinhelm.models import EmailAddress
from coinhelm.repositories import UserRepository
from coinhelm.security import SecurityService, validate_password


def main() -> None:
    parser = argparse.ArgumentParser(description="Create the first CoinHelm administrator")
    parser.add_argument("--config", required=True)
    parser.add_argument("--email", required=True)
    args = parser.parse_args()

    try:
        email = TypeAdapter(EmailAddress).validate_python(args.email)
    except ValidationError as exc:
        raise SystemExit("Email is not valid") from exc

    password = getpass.getpass("New administrator password: ")
    confirmation = getpass.getpass("Repeat password: ")
    if password != confirmation:
        raise SystemExit("Passwords do not match")
    problems = validate_password(password)
    if problems:
        raise SystemExit("; ".join(problems))

    config = load_config(args.config)
    database = Database(config.database)
    repository = UserRepository(database)
    if repository.by_email(email):
        raise SystemExit("A user with this email already exists")
    security = SecurityService(config.security)
    user = repository.create(email, security.hash_password(password), role="admin")
    print(f"Created administrator {user['email']}")


if __name__ == "__main__":
    main()
