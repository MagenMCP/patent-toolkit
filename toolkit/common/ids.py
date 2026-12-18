"""UUID strings for row identifiers."""

from __future__ import annotations

import uuid


class UUIDStr(str):
    """A UUID in its canonical string form."""

    @classmethod
    def generate(cls) -> "UUIDStr":
        return cls(str(uuid.uuid4()))

    @classmethod
    def validate(cls, value: str) -> "UUIDStr":
        try:
            uuid.UUID(value)
        except ValueError:
            raise ValueError(f"Invalid UUID: {value}") from None
        return cls(value)
