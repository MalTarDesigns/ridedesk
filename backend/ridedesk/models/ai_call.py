import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import Numeric, String, Text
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
