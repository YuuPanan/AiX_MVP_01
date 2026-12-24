from collections.abc import Iterator
from datetime import UTC, datetime
from functools import lru_cache
from os import environ

from sqlalchemy import URL, create_engine, event, make_url, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import ArgumentError
from sqlalchemy.orm import DeclarativeBase, Session

from .settings import secret


class Base(DeclarativeBase):
    pass


def utcnow() -> datetime:
    return datetime.now(UTC)


def database_url() -> URL:
    if environ.get("AIX_ENV") != "pilot" or any(name.startswith("AIX_SANDBOX_") for name in environ):
        raise RuntimeError("This workspace requires AIX_ENV=pilot and no sandbox settings")
    try:
        url = make_url(secret("DATABASE_URL"))
    except (KeyError, ValueError, ArgumentError):
        raise RuntimeError("Set DATABASE_URL for the pilot PostgreSQL database") from None
    if (
        url.get_backend_name() != "postgresql" or url.database != "aix"
        or not url.host or not url.username or url.username.casefold() == "aix_mvp_sandbox"
        or url.query.keys() - {"sslmode", "sslrootcert", "sslcert", "sslkey", "connect_timeout"}
    ):
        raise RuntimeError("DATABASE_URL must select the pilot PostgreSQL database aix with a pilot role")
    return url.set(drivername="postgresql+psycopg")


class SchemaMismatch(RuntimeError):
    pass


def verify_schema(db: Connection | Session, expected: str) -> None:
    # A second Alembic head is a mismatch even if the first row is the expected revision.
    heads = db.execute(text("SELECT version_num FROM public.alembic_version LIMIT 2")).scalars().all()
    if heads != [expected]:
        raise SchemaMismatch("Pilot database must be at the release Alembic revision")
    controls = db.scalar(text("""
        SELECT EXISTS (SELECT FROM public.pilot_intake WHERE id = 1 AND paused IS NOT NULL)
            AND (SELECT count(*) FROM public.market_intake
                 WHERE market IN ('TOKEN_API', 'COMPUTE') AND paused IS NOT NULL) = 2
    """))
    if not controls:
        raise SchemaMismatch("Pilot intake control is unavailable")


def verify_runtime_role(connection: Connection) -> None:
    excessive = connection.scalar(text("""
        SELECT has_database_privilege(current_database(), 'CREATE, TEMP')
            OR has_schema_privilege('public', 'CREATE')
            OR EXISTS (
                SELECT FROM pg_roles
                WHERE pg_has_role(oid, 'MEMBER') AND (
                    rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls
                    OR rolname IN ('pg_read_all_data', 'pg_write_all_data', 'pg_read_server_files',
                                   'pg_write_server_files', 'pg_execute_server_program')
                )
            )
            OR EXISTS (SELECT FROM pg_database WHERE datname = current_database() AND pg_has_role(datdba, 'MEMBER'))
            OR EXISTS (
                SELECT FROM pg_class
                WHERE relnamespace = 'public'::regnamespace AND relkind IN ('r', 'p') AND (
                    pg_has_role(relowner, 'MEMBER') OR has_table_privilege(oid, 'TRUNCATE, TRIGGER')
                )
            )
            OR has_table_privilege('public.alembic_version', 'INSERT, UPDATE, DELETE')
            OR has_table_privilege('public.audit_logs', 'UPDATE, DELETE')
            OR has_table_privilege('public.attachments', 'UPDATE, DELETE')
            OR has_any_column_privilege('public.alembic_version', 'INSERT, UPDATE')
            OR has_any_column_privilege('public.audit_logs', 'UPDATE')
            OR has_any_column_privilege('public.attachments', 'UPDATE')
    """))
    if excessive:
        raise RuntimeError("Pilot Web requires a restricted database runtime role")


@lru_cache(maxsize=1)
def engine() -> Engine:
    result = create_engine(
        database_url(), pool_pre_ping=True, hide_parameters=True, isolation_level="READ COMMITTED",
    )

    @event.listens_for(result, "connect")
    def verify_pilot_database(connection, _record):
        with connection.cursor() as cursor:
            cursor.execute("SELECT current_database(), current_user, session_user, current_schema()")
            name, role, login, schema = cursor.fetchone()
        connection.rollback()
        if name != "aix" or "aix_mvp_sandbox" in (role.casefold(), login.casefold()) or schema != "public":
            raise RuntimeError("Connected database, role or schema is outside the pilot boundary")

    return result


def database() -> Iterator[Session]:
    with Session(engine()) as session:
        yield session
