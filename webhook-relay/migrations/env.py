"""
Alembic environment configuration.

Key changes from the generated default:
1. We pull the DATABASE_URL from our app's settings (not from alembic.ini),
   so there is a single source of truth for the connection string.
2. We import app.db.Base so that `alembic revision --autogenerate` can
   diff the ORM models against the live schema automatically.
3. We use pool.NullPool for migrations: each `alembic upgrade` run opens
   one connection, runs migrations, then closes it.  Using a real pool
   would leave idle connections open after the migration process exits.
"""

from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool

from alembic import context

# Alembic Config object
config = context.config

# Set up Python logging from alembic.ini [loggers] section
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# ── Import our app's Base and settings ────────────────────────────────────
# This must come after fileConfig so logging is already configured.
from app.db import Base          # noqa: E402 — import order intentional
from app.config import settings  # noqa: E402
import app.models                # noqa: E402, F401 — registers all ORM models with Base.metadata

# Override the sqlalchemy.url from alembic.ini with the value from our env.
# This means we never hardcode the DB URL in alembic.ini.
# "%" must be doubled: ConfigParser interpolation rejects URL-encoded passwords (p%40ss) otherwise.
config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))

# target_metadata tells autogenerate which ORM models to compare against DB.
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """
    Offline mode: emit SQL to stdout without connecting to the DB.
    Useful for generating a SQL script to review before running it.
    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """
    Online mode: connect to the DB and apply migrations directly.
    NullPool is used so the engine doesn't hold connections after finishing.
    """
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
