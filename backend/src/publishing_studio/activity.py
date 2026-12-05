"""Sanitized activity/event log (no tokens, signed URLs or provider bodies)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from .models import ActivityEvent
from .security import redact


def record(
    db: Session,
    *,
    user_id: uuid.UUID,
    resource_type: str,
    resource_id: uuid.UUID | None,
    event_type: str,
    at: datetime,
    **details: Any,
) -> None:
    clean = {k: (redact(v)[:300] if isinstance(v, str) else v) for k, v in details.items() if v is not None}
    db.add(ActivityEvent(
        user_id=user_id, resource_type=resource_type, resource_id=resource_id,
        event_type=event_type, created_at=at, details=clean,
    ))
