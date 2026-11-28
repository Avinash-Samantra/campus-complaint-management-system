from flask import abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import case, func, or_

from app.decorators import role_required
from app.extensions import db
from app.models import PRIORITIES, Assignment, Complaint, Notification
from app.staff import staff_bp
from app.utils.helpers import transition_complaint_status
from app.utils.notifications import create_notification, notify_admins

STAFF_ALLOWED_TARGETS = {
    "Assigned": ("In Progress",),
    "Reopened": ("In Progress",),
    "In Progress": ("Resolved",),
}


def _staff_assigned_query(staff_id: int):
    """Return a query of complaints whose most recent assignment belongs to staff_id."""
    latest_assignment_ids = (
        db.session.query(func.max(Assignment.id).label("max_id"))
        .group_by(Assignment.complaint_id)
        .subquery()
    )
    assigned_complaint_ids = (
        db.session.query(Assignment.complaint_id)
        .join(latest_assignment_ids, Assignment.id == latest_assignment_ids.c.max_id)
        .filter(Assignment.staff_id == staff_id)
    )
    return Complaint.query.filter(Complaint.id.in_(assigned_complaint_ids))


def _get_staff_complaint_or_403(complaint_id: int) -> Complaint:
    complaint = db.session.get(Complaint, complaint_id)
    if not complaint:
        abort(404)
    current = complaint.current_assignment
    if not current or current.staff_id != current_user.id:
        abort(403)
    return complaint


@staff_bp.route("/dashboard", methods=["GET"])
@login_required
@role_required("staff")
def dashboard():
    base_query = _staff_assigned_query(current_user.id)

    assigned_count = base_query.filter(Complaint.status == "Assigned").count()
    reopened_count = base_query.filter(Complaint.status == "Reopened").count()
    in_progress_count = base_query.filter(Complaint.status == "In Progress").count()
    completed_count = base_query.filter(
        Complaint.status.in_(["Resolved", "Closed"])
    ).count()
    active_workload = assigned_count + reopened_count + in_progress_count

    priority_order = case(
        (Complaint.priority == "Urgent", 1),
        (Complaint.priority == "High", 2),
        (Complaint.priority == "Medium", 3),
        else_=4,
    )
    active_complaints = (
        base_query.filter(Complaint.status.in_(["Assigned", "Reopened", "In Progress"]))
        .order_by(priority_order, Complaint.updated_at.desc())
        .limit(8)
        .all()
    )
    recent_notifications = (
        Notification.query.filter_by(user_id=current_user.id)
        .order_by(Notification.created_at.desc(), Notification.id.desc())
        .limit(5)
        .all()
    )

    return render_template(
        "staff/dashboard.html",
        stats={
            "active_workload": active_workload,
            "assigned": assigned_count + reopened_count,
            "in_progress": in_progress_count,
            "completed": completed_count,
        },
        active_complaints=active_complaints,
        recent_notifications=recent_notifications,
    )


@staff_bp.route("/complaints", methods=["GET"])
@login_required
@role_required("staff")
def complaints():
    q = (request.args.get("q") or "").strip()
    view = (request.args.get("view") or "active").strip()
    priority_filter = (request.args.get("priority") or "").strip()
    page = request.args.get("page", 1, type=int)

    query = _staff_assigned_query(current_user.id)

    if view == "completed":
        query = query.filter(Complaint.status.in_(["Resolved", "Closed"]))
    elif view == "all":
        pass
    else:
        view = "active"
        query = query.filter(Complaint.status.in_(["Assigned", "Reopened", "In Progress"]))

    if q:
        like_term = f"%{q}%"
        query = query.filter(
            or_(
                Complaint.complaint_code.ilike(like_term),
                Complaint.title.ilike(like_term),
                Complaint.location.ilike(like_term),
            )
        )
    if priority_filter in PRIORITIES:
        query = query.filter(Complaint.priority == priority_filter)

    pagination = query.order_by(
        Complaint.updated_at.desc(), Complaint.id.desc()
    ).paginate(
        page=page,
        per_page=current_app.config.get("ITEMS_PER_PAGE", 10),
        error_out=False,
    )

    return render_template(
        "staff/complaints.html",
        pagination=pagination,
        priorities=PRIORITIES,
        filters={"q": q, "view": view, "priority": priority_filter},
    )


@staff_bp.route("/complaints/<int:complaint_id>", methods=["GET"])
@login_required
@role_required("staff")
def complaint_detail(complaint_id: int):
    complaint = _get_staff_complaint_or_403(complaint_id)
    allowed_next = STAFF_ALLOWED_TARGETS.get(complaint.status, ())
    return render_template(
        "staff/complaint_detail.html",
        complaint=complaint,
        allowed_next=allowed_next,
    )


@staff_bp.route("/complaints/<int:complaint_id>/update-status", methods=["POST"])
@login_required
@role_required("staff")
def update_status(complaint_id: int):
    complaint = _get_staff_complaint_or_403(complaint_id)
    new_status = (request.form.get("status") or "").strip()
    remarks = (request.form.get("remarks") or "").strip()

    allowed_targets = STAFF_ALLOWED_TARGETS.get(complaint.status, ())
    if new_status not in allowed_targets:
        flash(
            f"Staff cannot transition a complaint from '{complaint.status}' to '{new_status}'.",
            "danger",
        )
        return (
            render_template(
                "staff/complaint_detail.html",
                complaint=complaint,
                allowed_next=allowed_targets,
            ),
            400,
        )

    if not remarks:
        flash("Please enter progress or resolution remarks.", "danger")
        return (
            render_template(
                "staff/complaint_detail.html",
                complaint=complaint,
                allowed_next=allowed_targets,
            ),
            400,
        )

    try:
        transition_complaint_status(complaint, current_user, new_status, remarks=remarks)
    except ValueError as exc:
        flash(str(exc), "danger")
        return (
            render_template(
                "staff/complaint_detail.html",
                complaint=complaint,
                allowed_next=allowed_targets,
            ),
            400,
        )

    create_notification(
        complaint.student_id,
        f"Complaint {complaint.complaint_code} status updated to {new_status} by {current_user.name}.",
        complaint_id=complaint.id,
    )
    if new_status == "Resolved":
        notify_admins(
            f"Complaint {complaint.complaint_code} was marked Resolved by {current_user.name}.",
            complaint_id=complaint.id,
        )

    db.session.commit()
    flash(f"Complaint status updated to {new_status}.", "success")
    return redirect(url_for("staff.complaint_detail", complaint_id=complaint.id))
