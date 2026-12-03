"""AI help for unusual online requests: a draft reply and suggested flags.

Both are suggestions for the owner. Nothing here sends a message or changes a
booking's flags, status or price: the result is stored on its own column and
shown in the inbox, and the owner decides what to do with it.
"""

from typing import Literal

from pydantic import BaseModel


class SuggestedFlag(BaseModel):
    key: str
    reason: str


class AiSuggestion(BaseModel):
    """What the inbox shows. `unavailable` means the AI call failed; reply from the template."""

    status: Literal["ready", "unavailable"]
    reply: str | None = None
    flags: list[SuggestedFlag] = []
