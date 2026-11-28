from flask import abort, current_app, make_response, redirect, send_from_directory, url_for
from flask_login import current_user, login_required

from app.complaints import complaints_bp
from app.extensions import db
from app.models import Complaint


def user_can_access_complaint(user, complaint: Complaint) -> bool:
    """Enforce server-side object-level permission for viewing a complaint."""
    if user.role == "admin":
        return True
    if user.role == "student":
        return complaint.student_id == user.id
    if user.role == "staff":
        assignment = complaint.current_assignment
        return assignment is not None and assignment.staff_id == user.id
    return False


@complaints_bp.route("/<int:complaint_id>", methods=["GET"])
@login_required
def detail(complaint_id: int):
    complaint = db.session.get(Complaint, complaint_id)
    if not complaint:
        abort(404)
    if not user_can_access_complaint(current_user, complaint):
        abort(403)

    if current_user.role == "admin":
        return redirect(url_for("admin.complaint_detail", complaint_id=complaint.id))
    if current_user.role == "staff":
        return redirect(url_for("staff.complaint_detail", complaint_id=complaint.id))
    return redirect(url_for("student.complaint_detail", complaint_id=complaint.id))


@complaints_bp.route("/<int:complaint_id>/evidence", methods=["GET"])
@login_required
def evidence(complaint_id: int):
    complaint = db.session.get(Complaint, complaint_id)
    if not complaint:
        abort(404)
    if not user_can_access_complaint(current_user, complaint):
        abort(403)
    if not complaint.image_filename:
        abort(404)

    response = make_response(
        send_from_directory(
            current_app.config["UPLOAD_FOLDER"],
            complaint.image_filename,
            as_attachment=False,
        )
    )
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response
