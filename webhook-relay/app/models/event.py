"""
Event ORM model.

Maps to the `events` table.
Stores incoming events durably before asynchronous dispatch to subscribed endpoints.

Idempotency:
- UNIQUE(account_id, idempotency_key) guarantees that an event cannot be ingested
  twice for the same tenant.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


class Event(Base):
    __tablename__ = "events"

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
    type: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
        index=True,
    )
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
    )
    idempotency_key: Mapped[str] = mapped_column(
        String(255),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )

    account = relationship("Account", back_populates="events")
    deliveries = relationship(
        "Delivery",
        back_populates="event",
        cascade="all, delete-orphan",
        foreign_keys="[Delivery.event_id]",
    )

    __table_args__ = (
        UniqueConstraint("account_id", "idempotency_key", name="uq_events_account_idempotency_key"),
        UniqueConstraint("id", "account_id", name="uq_events_id_account"),
    )

    def __repr__(self) -> str:
        return f"<Event id={self.id} type={self.type!r} key={self.idempotency_key!r}>"
