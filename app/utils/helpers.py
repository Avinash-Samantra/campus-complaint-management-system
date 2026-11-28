import secrets
from sqlalchemy import func
from app.extensions import db
from app.models import Assignment, Complaint, ComplaintHistory, Department, User, utcnow
from app.utils.notifications import create_notification


STATUS_META = {
    "Submitted": {"badge": "status-submitted", "color": "#2563EB"},
    "Under Review": {"badge": "status-review", "color": "#D97706"},
    "Assigned": {"badge": "status-assigned", "color": "#7C3AED"},
    "In Progress": {"badge": "status-progress", "color": "#0284C7"},
    "Resolved": {"badge": "status-resolved", "color": "#16A34A"},
    "Closed": {"badge": "status-closed", "color": "#475569"},
    "Rejected": {"badge": "status-rejected", "color": "#DC2626"},
    "Reopened": {"badge": "status-reopened", "color": "#EA580C"},
}

PRIORITY_META = {
    "Low": {"badge": "priority-low"},
    "Medium": {"badge": "priority-medium"},
    "High": {"badge": "priority-high"},
    "Urgent": {"badge": "priority-urgent"},
}


def role_home_endpoint(role: str) -> str:
    if role == "admin":
        return "admin.dashboard"
    if role == "staff":
        return "staff.dashboard"
    return "student.dashboard"


def generate_complaint_code() -> str:
    """Generate a unique, human-readable complaint code like CCMS-2026-0001."""
    year = utcnow().year
    prefix = f"CCMS-{year}-"
    max_id = db.session.query(func.coalesce(func.max(Complaint.id), 0)).scalar() or 0
    seq = max_id + 1
    for _ in range(25):
        candidate = f"{prefix}{seq:04d}"
        if not Complaint.query.filter_by(complaint_code=candidate).first():
            return candidate
        seq += 1
    return f"{prefix}{secrets.token_hex(3).upper()}"


def transition_complaint_status(
    complaint: Complaint,
    actor: User,
    new_status: str,
    remarks: str = "",
) -> ComplaintHistory:
    """
    Validate and apply a workflow status transition, creating a ComplaintHistory entry.
    Raises ValueError if the transition is not permitted.
    """
    if not complaint.can_transition_to(new_status):
        raise ValueError(
            f"Invalid status transition from '{complaint.status}' to '{new_status}'."
        )

    old_status = complaint.status
    complaint.status = new_status
    complaint.updated_at = utcnow()

    entry = ComplaintHistory(
        complaint_id=complaint.id,
        changed_by=actor.id,
        old_status=old_status,
        new_status=new_status,
        remarks=remarks.strip() or None,
    )
    db.session.add(entry)
    return entry


def assign_complaint_to_staff(
    complaint: Complaint,
    staff_user: User,
    actor: User,
    remarks: str = "",
    department: Department | None = None,
) -> Assignment:
    """
    Assign or reassign a complaint to an active staff member while preserving
    all historical Assignment records and logging ComplaintHistory.
    """
    if staff_user.role != "staff" or not staff_user.is_active:
        raise ValueError("Selected user must be an active staff member.")

    if department is not None:
        complaint.department_id = department.id
    elif staff_user.department_id is not None:
        complaint.department_id = staff_user.department_id

    assignment = Assignment(
        complaint_id=complaint.id,
        staff_id=staff_user.id,
        assigned_by=actor.id,
    )
    db.session.add(assignment)

    clean_remarks = remarks.strip()
    if complaint.status in ("Under Review", "Reopened"):
        note = clean_remarks or f"Assigned to {staff_user.name}."
        transition_complaint_status(complaint, actor, "Assigned", remarks=note)
    elif complaint.status in ("Assigned", "In Progress"):
        complaint.updated_at = utcnow()
        note = f"Reassigned to {staff_user.name}."
        if clean_remarks:
            note = f"{note} {clean_remarks}"
        db.session.add(
            ComplaintHistory(
                complaint_id=complaint.id,
                changed_by=actor.id,
                old_status=complaint.status,
                new_status=complaint.status,
                remarks=note,
            )
        )
    else:
        raise ValueError(
            f"Complaints in '{complaint.status}' status cannot be assigned. "
            "Move the complaint to Under Review first."
        )

    create_notification(
        staff_user.id,
        f"Complaint {complaint.complaint_code} ({complaint.title}) has been assigned to you.",
        complaint_id=complaint.id,
    )
    create_notification(
        complaint.student_id,
        f"Your complaint {complaint.complaint_code} has been assigned to {staff_user.name}.",
        complaint_id=complaint.id,
    )
    db.session.flush()
    db.session.expire(complaint, ["assignments"])
    return assignment
