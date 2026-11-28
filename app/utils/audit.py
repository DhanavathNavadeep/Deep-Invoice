from app.extensions import db
from app.models import AuditLog


def log_audit(
    entity_type: str,
    action: str,
    summary: str,
    business_id: int | None = None,
    user_id: int | None = None,
    entity_id: int | None = None,
) -> AuditLog:
    entry = AuditLog(
        business_id=business_id,
        user_id=user_id,
        entity_type=entity_type[:40],
        entity_id=entity_id,
        action=action[:60],
        summary=summary[:300],
    )
    db.session.add(entry)
    return entry
