"""Enforce database integrity constraints for F07.

Revision ID: b7e4c19a2d80
Revises: f11d90a85b73
Create Date: 2026-12-05

Locking & upgrade notes:
- Performs read-only pre-flight integrity checks before altering schema; aborts loudly
  without modifying rows if any existing violation is detected.
- Adds `deliveries.account_id` (nullable -> backfilled -> NOT NULL) plus composite FKs
  `(event_id, account_id)` and `(endpoint_id, account_id)`, unique `(event_id, endpoint_id)`,
  and status / counter / claim-lease CHECK constraints.
- Acquires ACCESS EXCLUSIVE locks during column/constraint creation; drain/stop workers
  before running `alembic upgrade head`.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "b7e4c19a2d80"
down_revision: Union[str, Sequence[str], None] = "f11d90a85b73"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_PREFLIGHT_CHECKS: list[tuple[str, str]] = [
    (
        "duplicate_delivery_pairs",
        "SELECT count(*) FROM (SELECT event_id, endpoint_id FROM deliveries GROUP BY event_id, endpoint_id HAVING count(*) > 1) AS dups",
    ),
    (
        "cross_tenant_deliveries",
        "SELECT count(*) FROM deliveries d JOIN events e ON e.id = d.event_id JOIN endpoints p ON p.id = d.endpoint_id WHERE e.account_id IS DISTINCT FROM p.account_id",
    ),
    (
        "invalid_delivery_status",
        "SELECT count(*) FROM deliveries WHERE status NOT IN ('pending', 'in_flight', 'succeeded', 'dead')",
    ),
    (
        "invalid_endpoint_status",
        "SELECT count(*) FROM endpoints WHERE status NOT IN ('active', 'disabled')",
    ),
    (
        "negative_delivery_attempt_count",
        "SELECT count(*) FROM deliveries WHERE attempt_count < 0",
    ),
    (
        "negative_endpoint_consecutive_failures",
        "SELECT count(*) FROM endpoints WHERE consecutive_failures < 0",
    ),
    (
        "invalid_delivery_claim_lease_state",
        "SELECT count(*) FROM deliveries WHERE NOT ((status = 'in_flight' AND lease_until IS NOT NULL) OR (status <> 'in_flight' AND claim_token IS NULL AND lease_until IS NULL))",
    ),
    (
        "invalid_attempt_no",
        "SELECT count(*) FROM delivery_attempts WHERE attempt_no < 1",
    ),
    (
        "negative_attempt_duration",
        "SELECT count(*) FROM delivery_attempts WHERE duration_ms IS NOT NULL AND duration_ms < 0",
    ),
    (
        "invalid_attempt_response_status",
        "SELECT count(*) FROM delivery_attempts WHERE response_status IS NOT NULL AND (response_status < 100 OR response_status > 599)",
    ),
]


def _assert_clean_existing_data() -> None:
    bind = op.get_bind()
    violations: dict[str, int] = {}
    for label, sql in _PREFLIGHT_CHECKS:
        count = int(bind.execute(sa.text(sql)).scalar_one())
        if count > 0:
            violations[label] = count
    if violations:
        details = ", ".join(f"{k}={v}" for k, v in sorted(violations.items()))
        raise RuntimeError(
            "Cannot apply F07 integrity constraints; existing data violates invariants "
            f"({details}). Remediate offending rows manually before upgrading."
        )


def upgrade() -> None:
    _assert_clean_existing_data()

    op.create_unique_constraint("uq_events_id_account", "events", ["id", "account_id"])
    op.create_unique_constraint("uq_endpoints_id_account", "endpoints", ["id", "account_id"])
    op.create_check_constraint(
        "ck_endpoints_status_valid",
        "endpoints",
        "status IN ('active', 'disabled')",
    )
    op.create_check_constraint(
        "ck_endpoints_consecutive_failures_nonneg",
        "endpoints",
        "consecutive_failures >= 0",
    )

    op.add_column("deliveries", sa.Column("account_id", postgresql.UUID(as_uuid=True), nullable=True))
    op.execute("UPDATE deliveries d SET account_id = e.account_id FROM events e WHERE e.id = d.event_id")
    op.alter_column("deliveries", "account_id", nullable=False)
    op.create_index(op.f("ix_deliveries_account_id"), "deliveries", ["account_id"], unique=False)
    op.create_foreign_key(
        "deliveries_account_id_fkey",
        "deliveries",
        "accounts",
        ["account_id"],
        ["id"],
        ondelete="CASCADE",
    )

    op.create_unique_constraint("uq_deliveries_event_endpoint", "deliveries", ["event_id", "endpoint_id"])
    op.create_foreign_key(
        "fk_deliveries_event_account",
        "deliveries",
        "events",
        ["event_id", "account_id"],
        ["id", "account_id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_deliveries_endpoint_account",
        "deliveries",
        "endpoints",
        ["endpoint_id", "account_id"],
        ["id", "account_id"],
        ondelete="CASCADE",
    )
    op.create_check_constraint(
        "ck_deliveries_status_valid",
        "deliveries",
        "status IN ('pending', 'in_flight', 'succeeded', 'dead')",
    )
    op.create_check_constraint(
        "ck_deliveries_attempt_count_nonneg",
        "deliveries",
        "attempt_count >= 0",
    )
    op.create_check_constraint(
        "ck_deliveries_claim_lease_state",
        "deliveries",
        "(status = 'in_flight' AND lease_until IS NOT NULL) OR "
        "(status <> 'in_flight' AND claim_token IS NULL AND lease_until IS NULL)",
    )

    op.create_check_constraint(
        "ck_delivery_attempts_attempt_no_pos",
        "delivery_attempts",
        "attempt_no >= 1",
    )
    op.create_check_constraint(
        "ck_delivery_attempts_duration_nonneg",
        "delivery_attempts",
        "duration_ms IS NULL OR duration_ms >= 0",
    )
    op.create_check_constraint(
        "ck_delivery_attempts_response_status_valid",
        "delivery_attempts",
        "response_status IS NULL OR (response_status >= 100 AND response_status <= 599)",
    )


def downgrade() -> None:
    op.drop_constraint("ck_delivery_attempts_response_status_valid", "delivery_attempts", type_="check")
    op.drop_constraint("ck_delivery_attempts_duration_nonneg", "delivery_attempts", type_="check")
    op.drop_constraint("ck_delivery_attempts_attempt_no_pos", "delivery_attempts", type_="check")

    op.drop_constraint("ck_deliveries_claim_lease_state", "deliveries", type_="check")
    op.drop_constraint("ck_deliveries_attempt_count_nonneg", "deliveries", type_="check")
    op.drop_constraint("ck_deliveries_status_valid", "deliveries", type_="check")
    op.drop_constraint("fk_deliveries_endpoint_account", "deliveries", type_="foreignkey")
    op.drop_constraint("fk_deliveries_event_account", "deliveries", type_="foreignkey")
    op.drop_constraint("uq_deliveries_event_endpoint", "deliveries", type_="unique")
    op.drop_constraint("deliveries_account_id_fkey", "deliveries", type_="foreignkey")
    op.drop_index(op.f("ix_deliveries_account_id"), table_name="deliveries")
    op.drop_column("deliveries", "account_id")

    op.drop_constraint("ck_endpoints_consecutive_failures_nonneg", "endpoints", type_="check")
    op.drop_constraint("ck_endpoints_status_valid", "endpoints", type_="check")
    op.drop_constraint("uq_endpoints_id_account", "endpoints", type_="unique")
    op.drop_constraint("uq_events_id_account", "events", type_="unique")
