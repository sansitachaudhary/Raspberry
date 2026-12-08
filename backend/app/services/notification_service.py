from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from app.models.notification import Notification
from app.models.user import User


def notify(
    db: Session,
    user_id: int,
    notification_type: str,
    title: str,
    message: str,
    related_entity_type: str | None = None,
    related_entity_id: int | None = None,
) -> Notification:
    """Add a notification to the caller's transaction; callers decide when to commit."""
    recipient = db.get(User, user_id)
    if recipient is None:
        raise ValueError("Notification recipient does not exist")
    if related_entity_type and related_entity_id is not None:
        event_key = f"{user_id}:{notification_type}:{related_entity_type}:{related_entity_id}"
        existing = db.scalar(select(Notification).where(Notification.event_key == event_key))
        if existing is None:
            # Also recognize pre-migration event rows, whose event_key is NULL.
            existing = db.scalar(select(Notification).where(
                Notification.user_id == user_id,
                Notification.notification_type == notification_type,
                Notification.related_entity_type == related_entity_type,
                Notification.related_entity_id == related_entity_id,
            ))
        if existing is not None:
            return existing
        values = dict(
            user_id=user_id,
            notification_type=notification_type,
            title=title,
            message=message,
            related_entity_type=related_entity_type,
            related_entity_id=related_entity_id,
            event_key=event_key,
        )
        dialect = db.get_bind().dialect.name
        if dialect == "postgresql":
            statement = pg_insert(Notification).values(**values).on_conflict_do_nothing(
                index_elements=[Notification.event_key]
            )
        elif dialect == "sqlite":
            statement = sqlite_insert(Notification).values(**values).on_conflict_do_nothing(
                index_elements=[Notification.event_key]
            )
        else:
            # Other dialects rely on the unique index; callers should retry a
            # unique conflict after rolling back their transaction.
            item = Notification(**values)
            db.add(item)
            db.flush()
            return item
        db.execute(statement)
        created = db.scalar(select(Notification).where(Notification.event_key == event_key))
        if created is None:
            raise RuntimeError("Notification event insert did not produce a row")
        return created
    item = Notification(
        user_id=user_id,
        notification_type=notification_type,
        title=title,
        message=message,
        related_entity_type=related_entity_type,
        related_entity_id=related_entity_id,
    )
    db.add(item)
    db.flush()
    return item


def mark_read(db: Session, item: Notification) -> Notification:
    if not item.is_read:
        item.is_read = True
        item.read_at = datetime.now(timezone.utc)
        db.flush()
    return item
