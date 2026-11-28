import io
import pytest
from sqlalchemy.exc import IntegrityError

from app.extensions import db
from app.models import (
    Assignment,
    Complaint,
    ComplaintHistory,
    Department,
    Feedback,
    Notification,
    User,
)
from app.utils.helpers import assign_complaint_to_staff, transition_complaint_status
from tests.conftest import extract_csrf_token, login_as, logout, make_png_bytes


def test_complaint_creation_with_valid_and_invalid_image(client, app, seeded_users):
    login_as(client, "alice@campus.edu", "StudentPass123")
    form_page = client.get("/student/complaints/new")
    token = extract_csrf_token(form_page.data)

    # Reject disguised executable / non-image file
    bad_upload = client.post(
        "/student/complaints/new",
        data={
            "csrf_token": token,
            "title": "Water leak near lab entrance",
            "category": "Plumbing",
            "priority": "High",
            "location": "Science Block Ground Floor",
            "description": "Continuous pipe leakage causing slippery floor near Lab 2.",
            "evidence": (io.BytesIO(b"MZ_FAKE_EXECUTABLE"), "payload.exe"),
        },
        content_type="multipart/form-data",
    )
    assert bad_upload.status_code == 400
    assert b"Only JPG, JPEG, and PNG" in bad_upload.data
    assert Complaint.query.count() == 0

    # Reject fake PNG extension with invalid magic bytes
    token = extract_csrf_token(bad_upload.data)
    fake_png = client.post(
        "/student/complaints/new",
        data={
            "csrf_token": token,
            "title": "Water leak near lab entrance",
            "category": "Plumbing",
            "priority": "High",
            "location": "Science Block Ground Floor",
            "description": "Continuous pipe leakage causing slippery floor near Lab 2.",
            "evidence": (io.BytesIO(b"not actually a png"), "fake.png"),
        },
        content_type="multipart/form-data",
    )
    assert fake_png.status_code == 400
    assert b"valid PNG image" in fake_png.data

    # Accept valid PNG image
    token = extract_csrf_token(fake_png.data)
    good_upload = client.post(
        "/student/complaints/new",
        data={
            "csrf_token": token,
            "title": "Water leak near lab entrance",
            "category": "Plumbing",
            "priority": "High",
            "location": "Science Block Ground Floor",
            "description": "Continuous pipe leakage causing slippery floor near Lab 2.",
            "evidence": (io.BytesIO(make_png_bytes()), "leak_photo.png"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert good_upload.status_code == 200
    complaint = Complaint.query.first()
    assert complaint is not None
    assert complaint.complaint_code.startswith("CCMS-")
    assert complaint.image_filename.endswith(".png")
    assert complaint.image_filename != "leak_photo.png"

    # Owner can view evidence; another student gets 403
    ev_resp = client.get(f"/complaints/{complaint.id}/evidence")
    assert ev_resp.status_code == 200
    assert ev_resp.headers["X-Content-Type-Options"] == "nosniff"
    logout(client)

    login_as(client, "bob@campus.edu", "StudentPass123")
    assert client.get(f"/complaints/{complaint.id}/evidence").status_code == 403


def test_full_workflow_transitions_history_reassignment_and_feedback(client, app, seeded_users):
    admin = seeded_users["admin"]
    student = seeded_users["student1"]
    staff1 = seeded_users["staff1"]
    staff2 = seeded_users["staff2"]

    c = Complaint(
        complaint_code="CCMS-2026-0042",
        student_id=student.id,
        title="Hostel Wi-Fi router down",
        description="No Wi-Fi signal on Hostel Block 2 second floor since yesterday evening.",
        category="Internet Connectivity",
        priority="Urgent",
        status="Submitted",
        location="Hostel Block 2, 2nd Floor",
    )
    db.session.add(c)
    db.session.flush()
    db.session.add(
        ComplaintHistory(
            complaint_id=c.id,
            changed_by=student.id,
            old_status=None,
            new_status="Submitted",
            remarks="Initial submission",
        )
    )
    db.session.commit()

    # Invalid direct jump Submitted -> Resolved must fail
    with pytest.raises(ValueError):
        transition_complaint_status(c, admin, "Resolved", "Skipping workflow")

    # Admin moves Submitted -> Under Review
    transition_complaint_status(c, admin, "Under Review", "Verified location")
    assert c.status == "Under Review"

    # Admin assigns to Staff 1 -> Assigned
    assign_complaint_to_staff(c, staff1, admin, "Please inspect switch")
    assert c.status == "Assigned"
    assert c.assigned_staff.id == staff1.id

    # Admin reassigns to Staff 2 -> assignment history preserved
    assign_complaint_to_staff(c, staff2, admin, "Reassigned to IT team")
    assert c.assigned_staff.id == staff2.id
    assert Assignment.query.filter_by(complaint_id=c.id).count() == 2

    # Staff 2 transitions Assigned -> In Progress -> Resolved via HTTP routes
    login_as(client, "staff2@campus.edu", "StaffPass123")
    staff_detail = client.get(f"/staff/complaints/{c.id}")
    token = extract_csrf_token(staff_detail.data)
    r1 = client.post(
        f"/staff/complaints/{c.id}/update-status",
        data={"csrf_token": token, "status": "In Progress", "remarks": "Inspecting access point"},
        follow_redirects=True,
    )
    assert r1.status_code == 200
    db.session.refresh(c)
    assert c.status == "In Progress"

    token = extract_csrf_token(r1.data)
    r2 = client.post(
        f"/staff/complaints/{c.id}/update-status",
        data={"csrf_token": token, "status": "Resolved", "remarks": "Replaced faulty PoE injector"},
        follow_redirects=True,
    )
    assert r2.status_code == 200
    db.session.refresh(c)
    assert c.status == "Resolved"
    logout(client)

    # Student submits feedback once; duplicate rejected
    login_as(client, "alice@campus.edu", "StudentPass123")
    st_detail = client.get(f"/student/complaints/{c.id}")
    token = extract_csrf_token(st_detail.data)
    fb1 = client.post(
        f"/student/complaints/{c.id}/feedback",
        data={"csrf_token": token, "rating": "5", "comments": "Quick fix!"},
        follow_redirects=True,
    )
    assert fb1.status_code == 200
    assert Feedback.query.filter_by(complaint_id=c.id, student_id=student.id).count() == 1

    # Duplicate feedback attempt rejected
    fb_dup = client.post(
        f"/student/complaints/{c.id}/feedback",
        data={"csrf_token": token, "rating": "1", "comments": "Duplicate"},
        follow_redirects=True,
    )
    assert b"already submitted feedback" in fb_dup.data
    assert Feedback.query.filter_by(complaint_id=c.id, student_id=student.id).count() == 1

    # Student reopens resolved complaint, then staff/admin can work on it again
    reopen_resp = client.post(
        f"/student/complaints/{c.id}/reopen",
        data={"csrf_token": token, "remarks": "Connection dropped again after 1 hour"},
        follow_redirects=True,
    )
    assert reopen_resp.status_code == 200
    db.session.refresh(c)
    assert c.status == "Reopened"

    # Verify audit trail recorded every transition
    statuses_recorded = [h.new_status for h in c.history]
    assert statuses_recorded == [
        "Submitted",
        "Under Review",
        "Assigned",
        "Assigned",
        "In Progress",
        "Resolved",
        "Reopened",
    ]
    assert Notification.query.filter_by(user_id=student.id).count() >= 3


def test_database_constraints_and_foreign_key_integrity(app, seeded_users):
    # Unique department name constraint
    dup_dept = Department(name="Electrical & Power", description="Duplicate")
    db.session.add(dup_dept)
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()

    # Foreign key integrity: invalid student_id rejected
    bad_complaint = Complaint(
        complaint_code="CCMS-BAD-0001",
        student_id=999999,
        title="Invalid student FK",
        description="Testing SQLite foreign key enforcement.",
        category="Other",
        priority="Low",
        status="Submitted",
        location="Nowhere",
    )
    db.session.add(bad_complaint)
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()

    # Required non-null fields
    missing_title = Complaint(
        complaint_code="CCMS-BAD-0002",
        student_id=seeded_users["student1"].id,
        title=None,
        description="Missing title",
        category="Other",
        priority="Low",
        status="Submitted",
        location="Block C",
    )
    db.session.add(missing_title)
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()

    # Unique feedback per (complaint_id, student_id)
    valid_c = Complaint(
        complaint_code="CCMS-2026-8888",
        student_id=seeded_users["student1"].id,
        title="Classroom fan noisy",
        description="Ceiling fan wobbles loudly during classes.",
        category="Electrical",
        priority="Low",
        status="Resolved",
        location="Room 12",
    )
    db.session.add(valid_c)
    db.session.flush()
    db.session.add(
        Feedback(complaint_id=valid_c.id, student_id=seeded_users["student1"].id, rating=4)
    )
    db.session.commit()

    db.session.add(
        Feedback(complaint_id=valid_c.id, student_id=seeded_users["student1"].id, rating=2)
    )
    with pytest.raises(IntegrityError):
        db.session.commit()
    db.session.rollback()
