from app.extensions import db
from app.models import Notification, User


def create_notification(
    user_id: int, message: str, complaint_id: int | None = None
) -> Notification:
    """Create a notification record for a user within the current transaction."""
    notification = Notification(
        user_id=user_id,
        complaint_id=complaint_id,
        message=message,
        is_read=False,
    )
    db.session.add(notification)
    return notification


def notify_admins(message: str, complaint_id: int | None = None) -> list[Notification]:
    """Send a notification to all active administrators."""
    admins = User.query.filter_by(role="admin", is_active=True).all()
    created = []
    for admin in admins:
        created.append(create_notification(admin.id, message, complaint_id=complaint_id))
    return created
