"""
Import all ORM models here so that:
1. Base.metadata knows about every table (required for Alembic autogenerate).
2. SQLAlchemy relationship resolution works (all mappers must be registered
   before any mapper is used).

This file is imported by migrations/env.py (which imports app.db.Base).
The import chain: env.py → app.db → app.models → all model classes.
"""

# M2: accounts
from app.models.account import Account  # noqa: F401

# M3: api_keys, endpoints
from app.models.api_key import ApiKey  # noqa: F401
from app.models.endpoint import Endpoint  # noqa: F401

# M4: events
from app.models.event import Event  # noqa: F401

# M5: deliveries
from app.models.delivery import Delivery, DeliveryAttempt  # noqa: F401
