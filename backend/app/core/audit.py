import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.audit import AuditEvent

GENESIS_HASH = "0" * 64


def _jsonable(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str)) if value is not None else None


def _ts(dt: datetime) -> str:
    """Canonical UTC timestamp; stable across DBs that drop tzinfo (SQLite) or keep it (Postgres)."""
    return (dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)).isoformat()


def _digest(prev_hash: str, payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256((prev_hash + canonical).encode()).hexdigest()


def record_audit(
    session: Session,
    *,
    actor_id=None,
    actor_email: str | None = None,
    action: str,
    object_type: str,
    object_id: str,
    before: Any = None,
    after: Any = None,
    reason: str | None = None,
    correlation_id: str | None = None,
    source: str = "api",
) -> AuditEvent:
    last = session.execute(
        select(AuditEvent.seq, AuditEvent.hash).order_by(AuditEvent.seq.desc()).limit(1)
    ).first()
    seq = (last.seq + 1) if last else 1
    prev_hash = last.hash if last else GENESIS_HASH
    now = datetime.now(UTC)
    before_j, after_j = _jsonable(before), _jsonable(after)
    payload = {
        "seq": seq, "occurred_at": _ts(now), "actor_id": str(actor_id) if actor_id else None,
        "actor_email": actor_email, "action": action, "object_type": object_type, "object_id": object_id,
        "before": before_j, "after": after_j, "reason": reason, "correlation_id": correlation_id, "source": source,
    }
    event = AuditEvent(
        seq=seq, occurred_at=now, actor_id=actor_id, actor_email=actor_email, action=action,
        object_type=object_type, object_id=object_id, before=before_j, after=after_j,
        reason=reason, correlation_id=correlation_id, source=source,
        prev_hash=prev_hash, hash=_digest(prev_hash, payload),
    )
    session.add(event)
    session.flush()
    return event


def verify_chain(session: Session) -> bool:
    """Recompute the hash chain; False if any event was altered or removed."""
    prev = GENESIS_HASH
    expected_seq = 1
    for e in session.scalars(select(AuditEvent).order_by(AuditEvent.seq)):
        payload = {
            "seq": e.seq, "occurred_at": _ts(e.occurred_at),
            "actor_id": str(e.actor_id) if e.actor_id else None, "actor_email": e.actor_email, "action": e.action,
            "object_type": e.object_type, "object_id": e.object_id,
            "before": e.before, "after": e.after, "reason": e.reason,
            "correlation_id": e.correlation_id, "source": e.source,
        }
        if e.seq != expected_seq or e.prev_hash != prev or e.hash != _digest(prev, payload):
            return False
        prev, expected_seq = e.hash, expected_seq + 1
    return True


def count_events(session: Session) -> int:
    return session.scalar(select(func.count()).select_from(AuditEvent)) or 0
