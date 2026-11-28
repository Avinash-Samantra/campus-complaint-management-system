from flask import abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_

from app.decorators import role_required
from app.extensions import db
from app.models import (
    CATEGORIES,
    PRIORITIES,
    STATUSES,
    Complaint,
    ComplaintHistory,
    Feedback,
    Notification,
)
from app.student import student_bp
from app.utils.helpers import generate_complaint_code, transition_complaint_status
from app.utils.notifications import create_notification, notify_admins
from app.utils.validators import validate_and_save_image


def _get_student_complaint_or_403(complaint_id: int) -> Complaint:
    complaint = db.session.get(Complaint, complaint_id)
    if not complaint:
        abort(404)
    if complaint.student_id != current_user.id:
        abort(403)
    return complaint


@student_bp.route("/dashboard", methods=["GET"])
@login_required
@role_required("student")
def dashboard():
    base_query = Complaint.query.filter_by(student_id=current_user.id)

    total_count = base_query.count()
    pending_count = base_query.filter(
        Complaint.status.in_(["Submitted", "Under Review", "Assigned", "Reopened"])
    ).count()
    in_progress_count = base_query.filter(Complaint.status == "In Progress").count()
    resolved_count = base_query.filter(
        Complaint.status.in_(["Resolved", "Closed"])
    ).count()

    recent_complaints = (
        base_query.order_by(Complaint.updated_at.desc(), Complaint.id.desc())
        .limit(5)
        .all()
    )
    recent_notifications = (
        Notification.query.filter_by(user_id=current_user.id)
        .order_by(Notification.created_at.desc(), Notification.id.desc())
        .limit(5)
        .all()
    )

    return render_template(
        "student/dashboard.html",
        stats={
            "total": total_count,
            "pending": pending_count,
            "in_progress": in_progress_count,
            "resolved": resolved_count,
        },
        recent_complaints=recent_complaints,
        recent_notifications=recent_notifications,
    )


@student_bp.route("/complaints", methods=["GET"])
@login_required
@role_required("student")
def complaints():
    q = (request.args.get("q") or "").strip()
    status_filter = (request.args.get("status") or "").strip()
    category_filter = (request.args.get("category") or "").strip()
    priority_filter = (request.args.get("priority") or "").strip()
    page = request.args.get("page", 1, type=int)

    query = Complaint.query.filter_by(student_id=current_user.id)

    if q:
        like_term = f"%{q}%"
        query = query.filter(
            or_(
                Complaint.complaint_code.ilike(like_term),
                Complaint.title.ilike(like_term),
                Complaint.location.ilike(like_term),
            )
        )
    if status_filter in STATUSES:
        query = query.filter(Complaint.status == status_filter)
    if category_filter in CATEGORIES:
        query = query.filter(Complaint.category == category_filter)
    if priority_filter in PRIORITIES:
        query = query.filter(Complaint.priority == priority_filter)

    pagination = query.order_by(
        Complaint.created_at.desc(), Complaint.id.desc()
    ).paginate(
        page=page,
        per_page=current_app.config.get("ITEMS_PER_PAGE", 10),
        error_out=False,
    )

    return render_template(
        "student/complaints.html",
        pagination=pagination,
        categories=CATEGORIES,
        priorities=PRIORITIES,
        statuses=STATUSES,
        filters={
            "q": q,
            "status": status_filter,
            "category": category_filter,
            "priority": priority_filter,
        },
    )


@student_bp.route("/complaints/new", methods=["GET", "POST"])
@login_required
@role_required("student")
def new_complaint():
    if request.method == "POST":
        title = (request.form.get("title") or "").strip()
        description = (request.form.get("description") or "").strip()
        category = (request.form.get("category") or "").strip()
        priority = (request.form.get("priority") or "").strip()
        location = (request.form.get("location") or "").strip()
        evidence = request.files.get("evidence")

        form_data = {
            "title": title,
            "description": description,
            "category": category,
            "priority": priority,
            "location": location,
        }

        errors = []
        if len(title) < 5 or len(title) > 200:
            errors.append("Complaint title must be between 5 and 200 characters.")
        if len(description) < 15:
            errors.append("Please provide a detailed description (at least 15 characters).")
        if category not in CATEGORIES:
            errors.append("Please select a valid complaint category.")
        if priority not in PRIORITIES:
            errors.append("Please select a valid priority level.")
        if len(location) < 2 or len(location) > 200:
            errors.append("Campus location must be between 2 and 200 characters.")

        image_filename = None
        if evidence and evidence.filename:
            try:
                image_filename = validate_and_save_image(
                    evidence,
                    current_app.config["UPLOAD_FOLDER"],
                    max_bytes=current_app.config["MAX_CONTENT_LENGTH"],
                )
            except ValueError as exc:
                errors.append(str(exc))

        if errors:
            for err in errors:
                flash(err, "danger")
            return (
                render_template(
                    "student/new_complaint.html",
                    categories=CATEGORIES,
                    priorities=PRIORITIES,
                    form_data=form_data,
                ),
                400,
            )

        complaint = Complaint(
            complaint_code=generate_complaint_code(),
            student_id=current_user.id,
            title=title,
            description=description,
            category=category,
            priority=priority,
            status="Submitted",
            location=location,
            image_filename=image_filename,
        )
        db.session.add(complaint)
        db.session.flush()

        history_entry = ComplaintHistory(
            complaint_id=complaint.id,
            changed_by=current_user.id,
            old_status=None,
            new_status="Submitted",
            remarks="Complaint submitted by student.",
        )
        db.session.add(history_entry)

        notify_admins(
            f"New {priority} priority complaint {complaint.complaint_code}: {complaint.title}.",
            complaint_id=complaint.id,
        )
        db.session.commit()

        flash(
            f"Complaint {complaint.complaint_code} has been submitted successfully.",
            "success",
        )
        return redirect(url_for("student.complaint_detail", complaint_id=complaint.id))

    return render_template(
        "student/new_complaint.html",
        categories=CATEGORIES,
        priorities=PRIORITIES,
        form_data={"priority": "Medium"},
    )


@student_bp.route("/complaints/<int:complaint_id>", methods=["GET"])
@login_required
@role_required("student")
def complaint_detail(complaint_id: int):
    complaint = _get_student_complaint_or_403(complaint_id)
    return render_template("student/complaint_detail.html", complaint=complaint)


@student_bp.route("/complaints/<int:complaint_id>/reopen", methods=["POST"])
@login_required
@role_required("student")
def reopen_complaint(complaint_id: int):
    complaint = _get_student_complaint_or_403(complaint_id)
    remarks = (request.form.get("remarks") or "").strip()

    if not remarks:
        flash("Please explain why the complaint is being reopened.", "danger")
        return render_template("student/complaint_detail.html", complaint=complaint), 400

    try:
        transition_complaint_status(complaint, current_user, "Reopened", remarks=remarks)
    except ValueError as exc:
        flash(str(exc), "danger")
        return render_template("student/complaint_detail.html", complaint=complaint), 400

    notify_admins(
        f"Complaint {complaint.complaint_code} was reopened by {current_user.name}.",
        complaint_id=complaint.id,
    )
    if complaint.assigned_staff:
        create_notification(
            complaint.assigned_staff.id,
            f"Complaint {complaint.complaint_code} assigned to you was reopened by the student.",
            complaint_id=complaint.id,
        )
    db.session.commit()
    flash("Complaint has been reopened and flagged for review.", "info")
    return redirect(url_for("student.complaint_detail", complaint_id=complaint.id))


@student_bp.route("/complaints/<int:complaint_id>/close", methods=["POST"])
@login_required
@role_required("student")
def close_complaint(complaint_id: int):
    complaint = _get_student_complaint_or_403(complaint_id)
    remarks = (request.form.get("remarks") or "Resolution confirmed by student.").strip()

    try:
        transition_complaint_status(complaint, current_user, "Closed", remarks=remarks)
    except ValueError as exc:
        flash(str(exc), "danger")
        return render_template("student/complaint_detail.html", complaint=complaint), 400

    if complaint.assigned_staff:
        create_notification(
            complaint.assigned_staff.id,
            f"Complaint {complaint.complaint_code} has been confirmed and closed by the student.",
            complaint_id=complaint.id,
        )
    db.session.commit()
    flash("Complaint marked as Closed.", "success")
    return redirect(url_for("student.complaint_detail", complaint_id=complaint.id))


@student_bp.route("/complaints/<int:complaint_id>/feedback", methods=["POST"])
@login_required
@role_required("student")
def submit_feedback(complaint_id: int):
    complaint = _get_student_complaint_or_403(complaint_id)

    if complaint.status not in ("Resolved", "Closed"):
        flash("Feedback can only be submitted after a complaint is resolved.", "warning")
        return render_template("student/complaint_detail.html", complaint=complaint), 400

    existing = Feedback.query.filter_by(
        complaint_id=complaint.id, student_id=current_user.id
    ).first()
    if existing:
        flash("You have already submitted feedback for this complaint.", "warning")
        return render_template("student/complaint_detail.html", complaint=complaint), 400

    rating_raw = request.form.get("rating")
    comments = (request.form.get("comments") or "").strip()
    try:
        rating = int(rating_raw)
    except (TypeError, ValueError):
        rating = 0

    if rating < 1 or rating > 5:
        flash("Please select a rating between 1 and 5.", "danger")
        return render_template("student/complaint_detail.html", complaint=complaint), 400

    feedback = Feedback(
        complaint_id=complaint.id,
        student_id=current_user.id,
        rating=rating,
        comments=comments or None,
    )
    db.session.add(feedback)
    db.session.commit()
    flash("Thank you for your feedback.", "success")
    return redirect(url_for("student.complaint_detail", complaint_id=complaint.id))
