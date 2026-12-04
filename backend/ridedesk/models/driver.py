import uuid

from sqlalchemy import String, UniqueConstraint, true
from sqlalchemy.orm import Mapped, mapped_column

from ridedesk.db import Base, TenantMixin, TimestampMixin


class Driver(TenantMixin, TimestampMixin, Base):
    """Someone the owner can put on a ride. Deactivated, never deleted, so past
    bookings keep their driver."""

    __tablename__ = "drivers"
    __table_args__ = (
        # Lets bookings reference a driver together with their own business_id,
        # so the database refuses another business's driver.
        UniqueConstraint("id", "business_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str] = mapped_column(String(40))
    email: Mapped[str | None] = mapped_column(String(320))
    active: Mapped[bool] = mapped_column(default=True, server_default=true())
