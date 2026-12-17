"""Load and validate database configuration on demand."""

import os
import re
from dataclasses import dataclass
from enum import Enum
from ipaddress import ip_address
from pathlib import Path

from dotenv import dotenv_values
from pydantic import SecretStr
from sqlalchemy import URL


class DatabaseConfigurationError(ValueError):
    """Database configuration is missing or invalid."""


class DatabaseTarget(str, Enum):
    DEVELOPMENT = "development"
    TESTING = "testing"


@dataclass(frozen=True)
class DatabaseSettings:
    target: DatabaseTarget
    host: str
    port: int
    development_database: str
    test_database: str | None
    username: str
    password: SecretStr

    def __post_init__(self) -> None:
        if not isinstance(self.target, DatabaseTarget):
            raise DatabaseConfigurationError("Select development or testing explicitly.")
        if not _valid_host(self.host):
            raise DatabaseConfigurationError("DUEDILLY_DB_HOST must be a hostname or IP address.")
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise DatabaseConfigurationError("DUEDILLY_DB_PORT must be an integer from 1 to 65535.")
        _validate_identifier("DUEDILLY_DB_DEV_NAME", self.development_database)
        _validate_identifier("DUEDILLY_DB_USER", self.username)
        if not isinstance(self.password, SecretStr):
            raise DatabaseConfigurationError("DUEDILLY_DB_PASSWORD must be supplied as a secret.")
        password = self.password.get_secret_value()
        if not password.strip() or "\x00" in password:
            raise DatabaseConfigurationError("DUEDILLY_DB_PASSWORD must be nonblank and contain no NUL.")
        if self.target is DatabaseTarget.TESTING or self.test_database is not None:
            _validate_identifier("DUEDILLY_DB_TEST_NAME", self.test_database)
            if self.test_database in (self.development_database, "duedilly_dev"):
                raise DatabaseConfigurationError(
                    "DUEDILLY_DB_TEST_NAME must identify a separate test database."
                )

    @property
    def database_name(self) -> str:
        if self.target is DatabaseTarget.TESTING:
            assert self.test_database is not None  # Validated at construction.
            return self.test_database
        return self.development_database

    def sqlalchemy_url(self) -> URL:
        return URL.create(
            "postgresql+psycopg",
            username=self.username,
            password=self.password.get_secret_value(),
            host=self.host,
            port=self.port,
            database=self.database_name,
        )


def _valid_host(host: str) -> bool:
    if not isinstance(host, str) or not host or len(host) > 253:
        return False
    try:
        ip_address(host)
    except ValueError:
        return all(
            re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
            for label in host.removesuffix(".").split(".")
        )
    return "%" not in host


def _validate_identifier(variable: str, value: str | None) -> None:
    if not isinstance(value, str) or not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", value):
        raise DatabaseConfigurationError(
            f"{variable} must be a lowercase PostgreSQL identifier of 1 to 63 characters."
        )


def load_database_settings(
    target: DatabaseTarget, *, env_file: Path | None = None
) -> DatabaseSettings:
    """Read the repository .env by default, with process environment overrides."""
    if env_file is None:
        env_file = Path(__file__).resolve().parents[2] / ".env"
    try:
        file_values = dotenv_values(env_file, interpolate=False, encoding="utf-8-sig")
    except (OSError, UnicodeError):
        pass
    else:
        def value(variable: str) -> str | None:
            return os.environ.get(variable, file_values.get(variable))

        port = value("DUEDILLY_DB_PORT")
        return DatabaseSettings(
            target=target,
            host=value("DUEDILLY_DB_HOST") or "",
            port=int(port) if port and re.fullmatch(r"[0-9]{1,5}", port) else 0,
            development_database=value("DUEDILLY_DB_DEV_NAME") or "",
            test_database=value("DUEDILLY_DB_TEST_NAME"),
            username=value("DUEDILLY_DB_USER") or "",
            password=SecretStr(value("DUEDILLY_DB_PASSWORD") or ""),
        )
    raise DatabaseConfigurationError("Could not read the database environment file.")
