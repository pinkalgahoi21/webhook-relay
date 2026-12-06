"""
Delivery & DeliveryAttempt ORM models.

Maps to:
- `deliveries`: Represents the delivery state machine for a specific event
  dispatched to a specific endpoint.
- `delivery_attempts`: Append-only audit log recording each HTTP attempt,
  response status, duration, and error.

Indexes:
- Composite index on (status, next_attempt_at) accelerates the worker's
  claim query for pending deliveries due for dispatch.
- Composite index on (status, lease_until) accelerates claiming timed-out
  in-flight deliveries from crashed workers.
"""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


class Delivery(Base):
    __tablename__ = "deliveries"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("accounts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    event_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("events.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    endpoint_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("endpoints.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default="pending",
        server_default="pending",
        index=True,
    )
    attempt_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )
    # Internal owner of the current lease. NULL for unclaimed and pre-migration rows.
    claim_token: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    next_attempt_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
        index=True,
    )
    lease_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
        index=True,
    )
    last_error: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        default=None,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    event = relationship("Event", back_populates="deliveries", foreign_keys=[event_id])
    endpoint = relationship("Endpoint", foreign_keys=[endpoint_id])
    attempts = relationship("DeliveryAttempt", back_populates="delivery", cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint("event_id", "endpoint_id", name="uq_deliveries_event_endpoint"),
        ForeignKeyConstraint(
            ["event_id", "account_id"],
            ["events.id", "events.account_id"],
            ondelete="CASCADE",
            name="fk_deliveries_event_account",
        ),
        ForeignKeyConstraint(
            ["endpoint_id", "account_id"],
            ["endpoints.id", "endpoints.account_id"],
            ondelete="CASCADE",
            name="fk_deliveries_endpoint_account",
        ),
        CheckConstraint("status IN ('pending', 'in_flight', 'succeeded', 'dead')", name="ck_deliveries_status_valid"),
        CheckConstraint("attempt_count >= 0", name="ck_deliveries_attempt_count_nonneg"),
        CheckConstraint(
            "(status = 'in_flight' AND lease_until IS NOT NULL) OR "
            "(status <> 'in_flight' AND claim_token IS NULL AND lease_until IS NULL)",
            name="ck_deliveries_claim_lease_state",
        ),
        Index("ix_deliveries_claim_pending", "status", "next_attempt_at"),
        Index("ix_deliveries_claim_lease", "status", "lease_until"),
    )

    def __repr__(self) -> str:
        return f"<Delivery id={self.id} event={self.event_id} endpoint={self.endpoint_id} status={self.status!r}>"


class DeliveryAttempt(Base):
    __tablename__ = "delivery_attempts"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.gen_random_uuid(),
    )
    delivery_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("deliveries.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    attempt_no: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    duration_ms: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )
    response_status: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )
    error: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    delivery = relationship("Delivery", back_populates="attempts")

    __table_args__ = (
        CheckConstraint("attempt_no >= 1", name="ck_delivery_attempts_attempt_no_pos"),
        CheckConstraint("duration_ms IS NULL OR duration_ms >= 0", name="ck_delivery_attempts_duration_nonneg"),
        CheckConstraint(
            "response_status IS NULL OR (response_status >= 100 AND response_status <= 599)",
            name="ck_delivery_attempts_response_status_valid",
        ),
        Index("ix_delivery_attempts_delivery_no", "delivery_id", "attempt_no"),
    )

    def __repr__(self) -> str:
        return f"<DeliveryAttempt id={self.id} delivery={self.delivery_id} attempt={self.attempt_no}>"
