"""Test-only safeguards for disposable databases and local Web clients."""

import os

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError, SQLAlchemyError

# Retire idle connections before the local Uvicorn server closes them at five seconds.
LOCAL_WEB_LIMITS = {"max_connections": 100, "max_keepalive_connections": 20, "keepalive_expiry": 2.0}


def scratch_url(variable, database, role):
    try:
        url = make_url(os.environ[variable])
    except (ArgumentError, KeyError, ValueError):
        raise SystemExit(f"Set {variable} to a disposable regression database URL") from None
    if (
        url.get_backend_name() != "postgresql" or url.host != "127.0.0.1"
        or not 49152 <= (url.port or 0) <= 65535 or url.database != database
        or url.username != role or not url.password or url.query
        or any(name.startswith("PG") for name in os.environ)
    ):
        raise SystemExit(f"{variable} must target the expected local regression role and database")
    return url.set(drivername="postgresql+psycopg")


def verify_scratch(variable, database, role, *, empty=False):
    url = scratch_url(variable, database, role)
    checker = create_engine(url, hide_parameters=True, connect_args={"connect_timeout": 5})
    try:
        with checker.connect() as connection:
            identity = connection.execute(text(
                "SELECT current_database(), session_user, current_user, current_setting('cluster_name')"
            )).one()
            if tuple(identity) != (database, role, role, "aix_local_regression"):
                raise SystemExit("Connected server is outside the isolated regression cluster")
            if empty and connection.scalar(text("SELECT EXISTS(SELECT 1 FROM pg_tables WHERE schemaname = 'public')")):
                raise SystemExit("Regression requires a fresh scratch database")
    except SQLAlchemyError:
        raise SystemExit(f"Unable to validate the regression target named by {variable}") from None
    finally:
        checker.dispose()
    return url
