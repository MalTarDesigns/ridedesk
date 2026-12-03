import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import DateTime, Numeric, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from ridedesk.db import Base, TenantMixin, TimestampMixin


class AiCall(TenantMixin, TimestampMixin, Base):
    """One request to a language model, kept whether it worked or not.

    It records what went in and what came back, so a bad parse can be traced,
    and the tokens, latency and cost, so the owner can see what the AI costs.
    """

    __tablename__ = "ai_calls"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # The time of the call itself, not of the transaction (as now() would be),
    # so the attempts of one request keep their order.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    # What the call was for, such as "intake_parse".
    purpose: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(100))
    # "ok", or why it failed: "invalid_output", "timeout", "refused" or "error".
    status: Mapped[str] = mapped_column(String(32))
    # The system and user prompts, as {"system": ..., "user": ...}.
    input: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # The model's reply exactly as received. Null when nothing came back.
    output: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int]
    output_tokens: Mapped[int]
    latency_ms: Mapped[int]
    # Null when the model's price is not known, rather than a wrong number.
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
