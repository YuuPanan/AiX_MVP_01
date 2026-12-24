"""Compare the migrated scratch database with the ORM without importing the HTTP application."""

from pathlib import Path
import sys

from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import CheckConstraint, inspect, text

from .scratch import verify_scratch


def main():
    verify_scratch("DATABASE_URL", "aix", "aix_regression")
    from aix.db import engine, verify_runtime_role
    from aix.models import Base

    assert not {"aix.main", "fastapi", "httpx", "uvicorn"} & sys.modules.keys()
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    heads = ScriptDirectory.from_config(config).get_heads()
    assert len(heads) == 1
    with engine().connect() as db:
        db.execute(text("SET TRANSACTION READ ONLY"))
        verify_runtime_role(db)
        context = MigrationContext.configure(db, opts={"compare_server_default": True})
        assert list(context.get_current_heads()) == heads
        inspector = inspect(db)
        tables = set(inspector.get_table_names(schema="public")) - {"alembic_version"}
        assert tables == set(Base.metadata.tables), tables ^ set(Base.metadata.tables)
        diff = compare_metadata(context, Base.metadata)
        assert not diff, diff
        # Alembic autogeneration does not compare arbitrary CHECK constraints.
        check_count = 0
        for name, table in Base.metadata.tables.items():
            physical = {c["name"]: c["sqltext"] for c in inspector.get_check_constraints(name, schema="public")}
            mapped = {c.name: c.sqltext for c in table.constraints if isinstance(c, CheckConstraint)}
            assert physical.keys() == mapped.keys(), (name, physical.keys() ^ mapped.keys())
            # Let PostgreSQL normalize casts and parentheses without executing the SELECT.
            quoted = db.dialect.identifier_preparer.quote_identifier(name)
            for key, expression in mapped.items():
                sql = expression.compile(dialect=db.dialect, compile_kwargs={"literal_binds": True})
                plan = db.exec_driver_sql(
                    f"EXPLAIN (VERBOSE, FORMAT JSON) SELECT ({physical[key]}), ({sql}) FROM public.{quoted}"
                ).scalar_one()
                actual, expected = plan[0]["Plan"]["Output"]
                assert actual == expected, (name, key, actual, expected)
            check_count += len(mapped)
        print(f"PASS revision {heads[0]}, {len(tables)} tables, {check_count} named checks, ORM and runtime role")


if __name__ == "__main__":
    main()
