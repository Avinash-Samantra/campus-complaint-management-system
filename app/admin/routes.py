import os
from collections import defaultdict
from datetime import datetime, time
from flask import abort, current_app, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import func, or_

from app.admin import admin_bp
from app.decorators import role_required
from app.extensions import db
from app.models import (
    CATEGORIES,
    PRIORITIES,
    STATUSES,
    VALID_TRANSITIONS,
    Complaint,
    ComplaintHistory,
    Department,
    User,
    utcnow,
)
from app.utils.helpers import assign_complaint_to_staff, transition_complaint_status
from app.utils.notifications import create_notification
from app.utils.validators import (
    is_valid_email,
    normalize_email,
    validate_password_strength,
)


@admin_bp.route("/dashboard", methods=["GET"])
@login_required
@role_required("admin")
def dashboard():
    total_count = Complaint.query.count()
    submitted_count = Complaint.query.filter_by(status="Submitted").count()
    pending_count = Complaint.query.filter(
        Complaint.status.in_(["Submitted", "Under Review", "Assigned", "Reopened"])
    ).count()
    in_progress_count = Complaint.query.filter_by(status="In Progress").count()
    resolved_count = Complaint.query.filter(
        Complaint.status.in_(["Resolved", "Closed"])
    ).count()
    rejected_count = Complaint.query.filter_by(status="Rejected").count()

    # Department-wise counts
    dept_rows = (
        db.session.query(Department.name, func.count(Complaint.id))
        .outerjoin(Complaint, Department.id == Complaint.department_id)
        .group_by(Department.id, Department.name)
        .order_by(Department.name.asc())
        .all()
    )
    unassigned_dept_count = Complaint.query.filter(
        Complaint.department_id.is_(None)
    ).count()

    dept_labels = [row[0] for row in dept_rows]
    dept_counts = [row[1] for row in dept_rows]
    if unassigned_dept_count > 0 or not dept_labels:
        dept_labels.append("Unassigned")
        dept_counts.append(unassigned_dept_count)

    # Category-wise distribution
    cat_rows = (
        db.session.query(Complaint.category, func.count(Complaint.id))
        .group_by(Complaint.category)
        .all()
    )
    cat_map = {cat: cnt for cat, cnt in cat_rows}
    category_labels = [c for c in CATEGORIES if cat_map.get(c, 0) > 0] or list(CATEGORIES)
    category_counts = [cat_map.get(c, 0) for c in category_labels]

    recent_complaints = (
        Complaint.query.order_by(Complaint.updated_at.desc(), Complaint.id.desc())
        .limit(8)
        .all()
    )

    return render_template(
        "admin/dashboard.html",
        stats={
            "total": total_count,
            "submitted": submitted_count,
            "pending": pending_count,
            "in_progress": in_progress_count,
            "resolved": resolved_count,
            "rejected": rejected_count,
        },
        dept_chart={"labels": dept_labels, "counts": dept_counts},
        category_chart={"labels": category_labels, "counts": category_counts},
        recent_complaints=recent_complaints,
    )


@admin_bp.route("/complaints", methods=["GET"])
@login_required
@role_required("admin")
def complaints():
    q = (request.args.get("q") or "").strip()
    status_filter = (request.args.get("status") or "").strip()
    category_filter = (request.args.get("category") or "").strip()
    priority_filter = (request.args.get("priority") or "").strip()
    dept_filter = request.args.get("department_id", type=int)
    date_from = (request.args.get("date_from") or "").strip()
    date_to = (request.args.get("date_to") or "").strip()
    page = request.args.get("page", 1, type=int)

    query = Complaint.query

    if q:
        like_term = f"%{q}%"
        query = query.join(User, Complaint.student_id == User.id).filter(
            or_(
                Complaint.complaint_code.ilike(like_term),
                Complaint.title.ilike(like_term),
                User.name.ilike(like_term),
                User.email.ilike(like_term),
            )
        )
    if status_filter in STATUSES:
        query = query.filter(Complaint.status == status_filter)
    if category_filter in CATEGORIES:
        query = query.filter(Complaint.category == category_filter)
    if priority_filter in PRIORITIES:
        query = query.filter(Complaint.priority == priority_filter)
    if dept_filter:
        query = query.filter(Complaint.department_id == dept_filter)
    if date_from:
        try:
            start_dt = datetime.strptime(date_from, "%Y-%m-%d")
            query = query.filter(Complaint.created_at >= start_dt)
        except ValueError:
            pass
    if date_to:
        try:
            end_dt = datetime.combine(
                datetime.strptime(date_to, "%Y-%m-%d").date(), time.max
            )
            query = query.filter(Complaint.created_at <= end_dt)
        except ValueError:
            pass

    pagination = query.order_by(
        Complaint.created_at.desc(), Complaint.id.desc()
    ).paginate(
        page=page,
        per_page=current_app.config.get("ITEMS_PER_PAGE", 10),
        error_out=False,
    )
    departments = Department.query.order_by(Department.name.asc()).all()

    return render_template(
        "admin/complaints.html",
        pagination=pagination,
        departments=departments,
        categories=CATEGORIES,
        priorities=PRIORITIES,
        statuses=STATUSES,
        filters={
            "q": q,
            "status": status_filter,
            "category": category_filter,
            "priority": priority_filter,
            "department_id": dept_filter,
            "date_from": date_from,
            "date_to": date_to,
        },
    )


def _render_complaint_detail(complaint: Complaint, status_code: int = 200):
    departments = Department.query.order_by(Department.name.asc()).all()
    staff_members = (
        User.query.filter_by(role="staff", is_active=True)
        .order_by(User.name.asc())
        .all()
    )
    allowed_next = VALID_TRANSITIONS.get(complaint.status, ())
    return (
        render_template(
            "admin/complaint_detail.html",
            complaint=complaint,
            departments=departments,
            staff_members=staff_members,
            priorities=PRIORITIES,
            allowed_next=allowed_next,
        ),
        status_code,
    )


@admin_bp.route("/complaints/<int:complaint_id>", methods=["GET"])
@login_required
@role_required("admin")
def complaint_detail(complaint_id: int):
    complaint = db.session.get(Complaint, complaint_id)
    if not complaint:
        abort(404)
    return _render_complaint_detail(complaint, 200)


@admin_bp.route("/complaints/<int:complaint_id>/priority", methods=["POST"])
@login_required
@role_required("admin")
def update_priority(complaint_id: int):
    complaint = db.session.get(Complaint, complaint_id)
    if not complaint:
        abort(404)

    new_priority = (request.form.get("priority") or "").strip()
    if new_priority not in PRIORITIES:
        flash("Invalid priority level selected.", "danger")
        return _render_complaint_detail(complaint, 400)

    old_priority = complaint.priority
    if old_priority != new_priority:
        complaint.priority = new_priority
        complaint.updated_at = utcnow()
        db.session.add(
            ComplaintHistory(
                complaint_id=complaint.id,
                changed_by=current_user.id,
                old_status=complaint.status,
                new_status=complaint.status,
                remarks=f"Priority changed from {old_priority} to {new_priority}.",
            )
        )
        db.session.commit()
        flash(f"Priority updated to {new_priority}.", "success")
    else:
        flash("Priority is unchanged.", "info")

    return redirect(url_for("admin.complaint_detail", complaint_id=complaint.id))


@admin_bp.route("/complaints/<int:complaint_id>/department", methods=["POST"])
@login_required
@role_required("admin")
def update_department(complaint_id: int):
    complaint = db.session.get(Complaint, complaint_id)
    if not complaint:
        abort(404)

    dept_id = request.form.get("department_id", type=int)
    dept = db.session.get(Department, dept_id) if dept_id else None
    if dept_id and not dept:
        flash("Selected department does not exist.", "danger")
        return _render_complaint_detail(complaint, 400)

    complaint.department_id = dept.id if dept else None
    complaint.updated_at = utcnow()
    dept_label = dept.name if dept else "Unassigned"
    db.session.add(
        ComplaintHistory(
            complaint_id=complaint.id,
            changed_by=current_user.id,
            old_status=complaint.status,
            new_status=complaint.status,
            remarks=f"Department set to {dept_label}.",
        )
    )
    db.session.commit()
    flash(f"Department updated to {dept_label}.", "success")
    return redirect(url_for("admin.complaint_detail", complaint_id=complaint.id))


@admin_bp.route("/complaints/<int:complaint_id>/assign", methods=["POST"])
@login_required
@role_required("admin")
def assign_complaint(complaint_id: int):
    complaint = db.session.get(Complaint, complaint_id)
    if not complaint:
        abort(404)

    staff_id = request.form.get("staff_id", type=int)
    dept_id = request.form.get("department_id", type=int)
    remarks = (request.form.get("remarks") or "").strip()

    staff_user = db.session.get(User, staff_id) if staff_id else None
    if not staff_user or staff_user.role != "staff" or not staff_user.is_active:
        flash("Please select an active staff member.", "danger")
        return _render_complaint_detail(complaint, 400)

    department = db.session.get(Department, dept_id) if dept_id else None
    if dept_id and not department:
        flash("Selected department does not exist.", "danger")
        return _render_complaint_detail(complaint, 400)

    try:
        assign_complaint_to_staff(
            complaint=complaint,
            staff_user=staff_user,
            actor=current_user,
            remarks=remarks,
            department=department,
        )
    except ValueError as exc:
        flash(str(exc), "danger")
        return _render_complaint_detail(complaint, 400)

    db.session.commit()
    flash(f"Complaint assigned to {staff_user.name}.", "success")
    return redirect(url_for("admin.complaint_detail", complaint_id=complaint.id))


@admin_bp.route("/complaints/<int:complaint_id>/status", methods=["POST"])
@login_required
@role_required("admin")
def update_status(complaint_id: int):
    complaint = db.session.get(Complaint, complaint_id)
    if not complaint:
        abort(404)

    new_status = (request.form.get("status") or "").strip()
    remarks = (request.form.get("remarks") or "").strip()

    if new_status == "Rejected" and not remarks:
        flash("Please provide remarks explaining why the complaint was rejected.", "danger")
        return _render_complaint_detail(complaint, 400)

    if new_status == "Assigned" and not complaint.current_assignment:
        flash("Use the staff assignment form to assign a staff member.", "warning")
        return _render_complaint_detail(complaint, 400)

    try:
        transition_complaint_status(complaint, current_user, new_status, remarks=remarks)
    except ValueError as exc:
        flash(str(exc), "danger")
        return _render_complaint_detail(complaint, 400)

    create_notification(
        complaint.student_id,
        f"Your complaint {complaint.complaint_code} status is now '{new_status}'.",
        complaint_id=complaint.id,
    )
    if complaint.assigned_staff and new_status in ("Closed", "In Progress"):
        create_notification(
            complaint.assigned_staff.id,
            f"Complaint {complaint.complaint_code} status changed to '{new_status}' by administrator.",
            complaint_id=complaint.id,
        )

    db.session.commit()
    flash(f"Complaint status updated to {new_status}.", "success")
    return redirect(url_for("admin.complaint_detail", complaint_id=complaint.id))


def _render_users_page(status_code: int = 200):
    q = (request.args.get("q") or "").strip()
    role_filter = (request.args.get("role") or "").strip()
    active_filter = (request.args.get("active") or "").strip()
    dept_filter = request.args.get("department_id", type=int)
    page = request.args.get("page", 1, type=int)

    query = User.query
    if q:
        like_term = f"%{q}%"
        query = query.filter(or_(User.name.ilike(like_term), User.email.ilike(like_term)))
    if role_filter in ("student", "staff", "admin"):
        query = query.filter(User.role == role_filter)
    if active_filter == "active":
        query = query.filter(User.is_active.is_(True))
    elif active_filter == "inactive":
        query = query.filter(User.is_active.is_(False))
    if dept_filter:
        query = query.filter(User.department_id == dept_filter)

    pagination = query.order_by(User.created_at.desc(), User.id.desc()).paginate(
        page=page,
        per_page=current_app.config.get("ITEMS_PER_PAGE", 10),
        error_out=False,
    )
    departments = Department.query.order_by(Department.name.asc()).all()

    return (
        render_template(
            "admin/users.html",
            pagination=pagination,
            departments=departments,
            filters={
                "q": q,
                "role": role_filter,
                "active": active_filter,
                "department_id": dept_filter,
            },
        ),
        status_code,
    )


@admin_bp.route("/users", methods=["GET"])
@login_required
@role_required("admin")
def users():
    return _render_users_page(200)


@admin_bp.route("/users/create-staff", methods=["GET", "POST"])
@login_required
@role_required("admin")
def create_staff():
    departments = Department.query.order_by(Department.name.asc()).all()

    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        email = normalize_email(request.form.get("email"))
        password = request.form.get("password") or ""
        department_id = request.form.get("department_id", type=int)
        is_active = bool(request.form.get("is_active", "on"))

        errors = []
        if len(name) < 2 or len(name) > 120:
            errors.append("Name must be between 2 and 120 characters.")
        if not is_valid_email(email):
            errors.append("Please enter a valid email address.")
        ok_pw, pw_msg = validate_password_strength(password)
        if not ok_pw:
            errors.append(pw_msg)
        if not errors and User.query.filter_by(email=email).first():
            errors.append("A user with this email already exists.")

        department = db.session.get(Department, department_id) if department_id else None
        if department_id and not department:
            errors.append("Selected department does not exist.")

        if errors:
            for err in errors:
                flash(err, "danger")
            return (
                render_template(
                    "admin/create_staff.html",
                    departments=departments,
                    form_data={
                        "name": name,
                        "email": email,
                        "department_id": department_id,
                    },
                ),
                400,
            )

        staff = User(
            name=name,
            email=email,
            role="staff",
            department_id=department.id if department else None,
            is_active=is_active,
        )
        staff.set_password(password)
        db.session.add(staff)
        db.session.commit()

        flash(f"Staff account created for {staff.name}.", "success")
        return redirect(url_for("admin.users", role="staff"))

    return render_template("admin/create_staff.html", departments=departments, form_data={})


@admin_bp.route("/users/<int:user_id>/edit", methods=["GET", "POST"])
@login_required
@role_required("admin")
def edit_user(user_id: int):
    user = db.session.get(User, user_id)
    if not user:
        abort(404)

    departments = Department.query.order_by(Department.name.asc()).all()

    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        email = normalize_email(request.form.get("email"))
        department_id = request.form.get("department_id", type=int)
        is_active = request.form.get("is_active") == "1"

        errors = []
        if len(name) < 2 or len(name) > 120:
            errors.append("Name must be between 2 and 120 characters.")
        if not is_valid_email(email):
            errors.append("Please enter a valid email address.")
        existing = User.query.filter(User.email == email, User.id != user.id).first()
        if existing:
            errors.append("Another user already uses this email address.")
        if user.id == current_user.id and not is_active:
            errors.append("You cannot deactivate your own administrator account.")

        department = db.session.get(Department, department_id) if department_id else None
        if department_id and not department:
            errors.append("Selected department does not exist.")

        if errors:
            for err in errors:
                flash(err, "danger")
            return render_template("admin/edit_user.html", user=user, departments=departments), 400

        user.name = name
        user.email = email
        if user.role == "staff":
            user.department_id = department.id if department else None
        user.is_active = is_active
        db.session.commit()

        flash(f"Updated account details for {user.name}.", "success")
        return redirect(url_for("admin.users"))

    return render_template("admin/edit_user.html", user=user, departments=departments)


@admin_bp.route("/users/<int:user_id>/toggle-active", methods=["POST"])
@login_required
@role_required("admin")
def toggle_user_active(user_id: int):
    user = db.session.get(User, user_id)
    if not user:
        abort(404)
    if user.id == current_user.id:
        flash("You cannot deactivate your own account.", "danger")
        return _render_users_page(400)

    user.is_active = not user.is_active
    db.session.commit()
    state_label = "activated" if user.is_active else "deactivated"
    flash(f"Account for {user.name} has been {state_label}.", "success")
    return redirect(url_for("admin.users"))


@admin_bp.route("/users/<int:user_id>/delete", methods=["POST"])
@login_required
@role_required("admin")
def delete_user(user_id: int):
    user = db.session.get(User, user_id)
    if not user:
        abort(404)
    if user.id == current_user.id:
        flash("You cannot delete your own administrator account.", "danger")
        return _render_users_page(400)
    if user.role == "admin":
        flash("Administrator accounts cannot be deleted.", "danger")
        return _render_users_page(400)
    if user.is_active:
        flash("Deactivate the user account before deleting it.", "warning")
        return _render_users_page(400)

    evidence_files = [
        c.image_filename for c in user.submitted_complaints if c.image_filename
    ]
    user_name = user.name
    user_email = user.email

    db.session.delete(user)
    db.session.commit()

    upload_folder = current_app.config.get("UPLOAD_FOLDER")
    if upload_folder:
        for filename in evidence_files:
            file_path = os.path.join(upload_folder, filename)
            if os.path.isfile(file_path):
                try:
                    os.remove(file_path)
                except OSError:
                    pass

    flash(f"User '{user_name}' ({user_email}) has been permanently deleted.", "success")
    return redirect(url_for("admin.users"))


@admin_bp.route("/departments", methods=["GET", "POST"])
@login_required
@role_required("admin")
def departments():
    if request.method == "POST":
        name = (request.form.get("name") or "").strip()
        description = (request.form.get("description") or "").strip()

        if len(name) < 2 or len(name) > 120:
            flash("Department name must be between 2 and 120 characters.", "danger")
        elif Department.query.filter(func.lower(Department.name) == name.lower()).first():
            flash("A department with this name already exists.", "danger")
        else:
            dept = Department(name=name, description=description or None)
            db.session.add(dept)
            db.session.commit()
            flash(f"Department '{dept.name}' created.", "success")
            return redirect(url_for("admin.departments"))

    dept_list = Department.query.order_by(Department.name.asc()).all()
    dept_stats = []
    for dept in dept_list:
        dept_stats.append(
            {
                "department": dept,
                "staff_count": dept.staff_members.filter_by(role="staff").count(),
                "complaint_count": dept.complaints.count(),
                "open_count": dept.complaints.filter(
                    Complaint.status.in_(
                        ["Submitted", "Under Review", "Assigned", "In Progress", "Reopened"]
                    )
                ).count(),
            }
        )

    return render_template("admin/departments.html", dept_stats=dept_stats)


@admin_bp.route("/departments/<int:dept_id>", methods=["GET", "POST"])
@login_required
@role_required("admin")
def department_detail(dept_id: int):
    dept = db.session.get(Department, dept_id)
    if not dept:
        abort(404)

    if request.method == "POST":
        action = request.form.get("action") or "update_dept"
        if action == "update_dept":
            name = (request.form.get("name") or "").strip()
            description = (request.form.get("description") or "").strip()
            duplicate = Department.query.filter(
                func.lower(Department.name) == name.lower(), Department.id != dept.id
            ).first()
            if len(name) < 2 or len(name) > 120:
                flash("Department name must be between 2 and 120 characters.", "danger")
            elif duplicate:
                flash("Another department already uses this name.", "danger")
            else:
                dept.name = name
                dept.description = description or None
                db.session.commit()
                flash("Department updated.", "success")
                return redirect(url_for("admin.department_detail", dept_id=dept.id))
        elif action == "associate_staff":
            staff_id = request.form.get("staff_id", type=int)
            staff_user = db.session.get(User, staff_id) if staff_id else None
            if not staff_user or staff_user.role != "staff":
                flash("Please select a valid staff member.", "danger")
            else:
                staff_user.department_id = dept.id
                db.session.commit()
                flash(f"{staff_user.name} associated with {dept.name}.", "success")
                return redirect(url_for("admin.department_detail", dept_id=dept.id))

    dept_complaints = (
        dept.complaints.order_by(Complaint.created_at.desc()).limit(25).all()
    )
    dept_staff = (
        User.query.filter_by(role="staff", department_id=dept.id)
        .order_by(User.name.asc())
        .all()
    )
    available_staff = (
        User.query.filter(
            User.role == "staff",
            or_(User.department_id.is_(None), User.department_id != dept.id),
        )
        .order_by(User.name.asc())
        .all()
    )

    return render_template(
        "admin/department_detail.html",
        department=dept,
        complaints=dept_complaints,
        dept_staff=dept_staff,
        available_staff=available_staff,
    )


@admin_bp.route("/reports", methods=["GET"])
@login_required
@role_required("admin")
def reports():
    all_complaints = Complaint.query.order_by(Complaint.created_at.asc()).all()
    total = len(all_complaints)
    resolved_statuses = {"Resolved", "Closed"}
    pending_statuses = {"Submitted", "Under Review", "Assigned", "In Progress", "Reopened"}

    resolved_count = sum(1 for c in all_complaints if c.status in resolved_statuses)
    pending_count = sum(1 for c in all_complaints if c.status in pending_statuses)
    rejected_count = sum(1 for c in all_complaints if c.status == "Rejected")
    resolution_rate = round((resolved_count / total) * 100, 1) if total else 0.0

    # Calculate resolution durations from created_at to first Resolved history timestamp
    resolved_entries = (
        db.session.query(
            ComplaintHistory.complaint_id,
            func.min(ComplaintHistory.created_at),
        )
        .filter(ComplaintHistory.new_status == "Resolved")
        .group_by(ComplaintHistory.complaint_id)
        .all()
    )
    resolved_at_map = {cid: ts for cid, ts in resolved_entries}

    resolution_hours: list[float] = []
    dept_resolution_hours: dict[str, list[float]] = defaultdict(list)

    for c in all_complaints:
        res_ts = resolved_at_map.get(c.id)
        if res_ts and res_ts >= c.created_at:
            hours = (res_ts - c.created_at).total_seconds() / 3600.0
            resolution_hours.append(hours)
            dept_name = c.department.name if c.department else "Unassigned"
            dept_resolution_hours[dept_name].append(hours)

    avg_resolution_hours = (
        round(sum(resolution_hours) / len(resolution_hours), 1)
        if resolution_hours
        else None
    )

    # Department statistics
    departments = Department.query.order_by(Department.name.asc()).all()
    dept_stats = []
    for dept in departments:
        d_complaints = [c for c in all_complaints if c.department_id == dept.id]
        d_total = len(d_complaints)
        d_resolved = sum(1 for c in d_complaints if c.status in resolved_statuses)
        d_pending = sum(1 for c in d_complaints if c.status in pending_statuses)
        d_hours = dept_resolution_hours.get(dept.name, [])
        dept_stats.append(
            {
                "name": dept.name,
                "total": d_total,
                "resolved": d_resolved,
                "pending": d_pending,
                "avg_hours": round(sum(d_hours) / len(d_hours), 1) if d_hours else None,
            }
        )
    unassigned_list = [c for c in all_complaints if c.department_id is None]
    if unassigned_list:
        u_hours = dept_resolution_hours.get("Unassigned", [])
        dept_stats.append(
            {
                "name": "Unassigned",
                "total": len(unassigned_list),
                "resolved": sum(
                    1 for c in unassigned_list if c.status in resolved_statuses
                ),
                "pending": sum(
                    1 for c in unassigned_list if c.status in pending_statuses
                ),
                "avg_hours": round(sum(u_hours) / len(u_hours), 1) if u_hours else None,
            }
        )

    # Category statistics
    category_counts = defaultdict(int)
    for c in all_complaints:
        category_counts[c.category] += 1
    category_stats = [
        {"name": cat, "count": category_counts[cat]}
        for cat in CATEGORIES
        if category_counts[cat] > 0
    ]

    # Monthly complaint trends
    monthly_counts: dict[str, int] = defaultdict(int)
    for c in all_complaints:
        monthly_counts[c.created_at.strftime("%Y-%m")] += 1
    sorted_months = sorted(monthly_counts.keys())
    monthly_chart = {
        "labels": sorted_months,
        "counts": [monthly_counts[m] for m in sorted_months],
    }

    return render_template(
        "admin/reports.html",
        summary={
            "total": total,
            "resolved": resolved_count,
            "pending": pending_count,
            "rejected": rejected_count,
            "resolution_rate": resolution_rate,
            "avg_resolution_hours": avg_resolution_hours,
        },
        dept_stats=dept_stats,
        category_stats=category_stats,
        monthly_chart=monthly_chart,
        generated_at=utcnow(),
    )
