"""Configuration and server-side admission checks for migration verification."""

import os
import re
from dataclasses import dataclass
from typing import Mapping

from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.engine import Connection

from src.database.config import DatabaseSettings, DatabaseTarget
from src.database.verify import verify_database_identity


class SandboxError(RuntimeError):
    """A credential-free explanation of a sandbox verification failure."""


@dataclass(frozen=True)
class MigrationSandbox:
    run_id: str
    port: int
    password: SecretStr

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[0-9a-f]{32}", self.run_id):
            raise SandboxError("Set DUEDILLY_MIGRATION_SANDBOX_ID to the provisioned 32-character lowercase hex ID.")
        if not 1 <= self.port <= 65535 or self.port in {5432, 5433}:
            raise SandboxError("Use a dedicated PostgreSQL port other than 5432 or 5433.")
        password = self.password.get_secret_value()
        if not password.strip() or "\x00" in password:
            raise SandboxError("Set DUEDILLY_MIGRATION_SANDBOX_PASSWORD in the private process environment.")

    @property
    def database(self) -> str:
        return f"duedilly_migration_{self.run_id}"

    @property
    def role(self) -> str:
        return f"duedilly_migrator_{self.run_id}"

    def settings(self) -> DatabaseSettings:
        return DatabaseSettings(
            DatabaseTarget.TESTING, "127.0.0.1", self.port, "duedilly_dev", self.database, self.role, self.password,
        )

    def verify(self, connection: Connection, *, require_exclusive: bool = True) -> None:
        """Verify the marked database and effective isolation on this connection.

        A worker may share the sandbox after an exclusive coordinator admits it.
        """
        verify_database_identity(connection, self.settings())
        facts = connection.execute(text("""
            SELECT pg_catalog.inet_server_addr() = '127.0.0.1'::inet AS local_address,
                   pg_catalog.shobj_description(db.oid, 'pg_database') AS marker,
                   db.datdba = role.oid AND NOT db.datistemplate
                   AND pg_catalog.has_database_privilege(role.oid, db.oid, 'TEMPORARY')
                   AND EXISTS (
                       SELECT FROM pg_catalog.pg_namespace ns
                       WHERE ns.nspname = 'public'
                         AND pg_catalog.has_schema_privilege(role.oid, ns.oid, 'USAGE')
                         AND pg_catalog.has_schema_privilege(role.oid, ns.oid, 'CREATE')
                   ) AS owns_sandbox,
                   EXISTS (
                       SELECT FROM pg_catalog.pg_roles r
                       WHERE r.oid = role.oid AND r.rolcanlogin
                         AND NOT (r.rolsuper OR r.rolcreatedb OR r.rolcreaterole
                                  OR r.rolreplication OR r.rolbypassrls OR r.rolinherit)
                   ) AND NOT EXISTS (
                       SELECT FROM pg_catalog.pg_auth_members m WHERE m.member = role.oid
                   ) AS restricted_role,
                   NOT EXISTS (
                       SELECT FROM pg_catalog.aclexplode(
                           COALESCE(db.datacl, pg_catalog.acldefault('d', db.datdba))
                       ) acl
                       WHERE acl.grantee <> role.oid AND acl.privilege_type = 'CONNECT'
                   ) AND NOT EXISTS (
                       SELECT FROM pg_catalog.pg_database other
                       WHERE other.oid <> db.oid AND (
                           other.datname IN ('duedilly_dev', 'duedilly_test')
                           OR other.datdba = role.oid
                           OR (other.datallowconn AND pg_catalog.has_database_privilege(role.oid, other.oid, 'CONNECT'))
                       )
                   ) AS isolated_database,
                   NOT EXISTS (
                       SELECT FROM pg_catalog.pg_stat_activity a
                       WHERE a.datid = db.oid AND a.pid <> pg_catalog.pg_backend_pid()
                         AND a.backend_type = 'client backend'
                   ) AS exclusive_session
            FROM pg_catalog.pg_database db
            JOIN pg_catalog.pg_roles role ON role.rolname = session_user
            WHERE db.datname = current_database()
        """)).mappings().one()
        if facts["marker"] != f"duedilly-migration-sandbox:{self.run_id}":
            raise SandboxError("Sandbox database marker does not match the provisioned run ID.")
        if not (facts["local_address"] and facts["owns_sandbox"] and facts["restricted_role"]):
            raise SandboxError("Sandbox endpoint, ownership or login privileges failed verification.")
        if not facts["isolated_database"] or (require_exclusive and not facts["exclusive_session"]):
            raise SandboxError("Sandbox isolation failed. Check other databases, PUBLIC CONNECT and active clients.")


def load_migration_sandbox(environment: Mapping[str, str] | None = None) -> MigrationSandbox:
    """Read dedicated process settings without loading application configuration."""
    environment = os.environ if environment is None else environment
    port = environment.get("DUEDILLY_MIGRATION_SANDBOX_PORT", "")
    if not re.fullmatch(r"[0-9]{1,5}", port):
        raise SandboxError("Set DUEDILLY_MIGRATION_SANDBOX_PORT to the isolated instance port.")
    return MigrationSandbox(
        environment.get("DUEDILLY_MIGRATION_SANDBOX_ID", ""),
        int(port),
        SecretStr(environment.get("DUEDILLY_MIGRATION_SANDBOX_PASSWORD", "")),
    )
