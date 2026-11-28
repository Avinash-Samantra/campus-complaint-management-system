from app.extensions import db
from app.models import Complaint, ComplaintHistory, User
from app.utils.helpers import assign_complaint_to_staff, transition_complaint_status
from tests.conftest import extract_csrf_token, login_as, logout


def test_student_registration_and_role_lock(client, app):
    resp = client.get("/auth/register")
    assert resp.status_code == 200
    token = extract_csrf_token(resp.data)

    # Attempt to inject role='admin' via public registration form
    post_resp = client.post(
        "/auth/register",
        data={
            "csrf_token": token,
            "name": "New Student",
            "email": "new.student@campus.edu",
            "password": "Password123",
            "confirm_password": "Password123",
            "role": "admin",
        },
        follow_redirects=True,
    )
    assert post_resp.status_code == 200
    assert b"Registration successful" in post_resp.data

    user = User.query.filter_by(email="new.student@campus.edu").first()
    assert user is not None
    assert user.role == "student"
    assert user.password_hash != "Password123"
    assert user.check_password("Password123")


def test_duplicate_email_registration_rejected(client, seeded_users):
    resp = client.get("/auth/register")
    token = extract_csrf_token(resp.data)
    post_resp = client.post(
        "/auth/register",
        data={
            "csrf_token": token,
            "name": "Duplicate Alice",
            "email": "alice@campus.edu",
            "password": "Password123",
            "confirm_password": "Password123",
        },
    )
    assert post_resp.status_code == 400
    assert b"already exists" in post_resp.data


def test_valid_invalid_and_deactivated_login(client, app, seeded_users):
    # Invalid password
    resp = client.get("/auth/login")
    token = extract_csrf_token(resp.data)
    bad_resp = client.post(
        "/auth/login",
        data={
            "csrf_token": token,
            "email": "alice@campus.edu",
            "password": "WrongPassword1",
        },
    )
    assert bad_resp.status_code == 401
    assert b"Invalid email address or password" in bad_resp.data

    # Valid login
    ok_resp = login_as(client, "alice@campus.edu", "StudentPass123")
    assert ok_resp.status_code == 200
    assert b"Welcome, Alice Student" in ok_resp.data

    # Logout must require POST
    get_logout = client.get("/auth/logout")
    assert get_logout.status_code == 405

    logout(client)

    # Deactivate user and verify login is rejected
    student = User.query.filter_by(email="alice@campus.edu").first()
    student.is_active = False
    db.session.commit()

    resp2 = client.get("/auth/login")
    token2 = extract_csrf_token(resp2.data)
    deactivated_resp = client.post(
        "/auth/login",
        data={
            "csrf_token": token2,
            "email": "alice@campus.edu",
            "password": "StudentPass123",
        },
    )
    assert deactivated_resp.status_code == 403
    assert b"deactivated" in deactivated_resp.data


def test_role_based_route_permissions(client, app, seeded_users):
    # Student cannot access admin or staff pages
    login_as(client, "alice@campus.edu", "StudentPass123")
    assert client.get("/admin/dashboard").status_code == 403
    assert client.get("/admin/users").status_code == 403
    assert client.get("/staff/dashboard").status_code == 403
    assert client.get("/staff/complaints").status_code == 403
    logout(client)

    # Staff cannot access admin or student pages
    login_as(client, "staff1@campus.edu", "StaffPass123")
    assert client.get("/admin/dashboard").status_code == 403
    assert client.get("/admin/users/create-staff").status_code == 403
    assert client.get("/student/dashboard").status_code == 403


def test_object_level_complaint_isolation(client, app, seeded_users):
    s1 = seeded_users["student1"]
    staff1 = seeded_users["staff1"]
    admin = seeded_users["admin"]

    complaint = Complaint(
        complaint_code="CCMS-2026-9001",
        student_id=s1.id,
        title="Broken projector in Room 101",
        description="The classroom projector fails to power on before morning lectures.",
        category="Classroom Maintenance",
        priority="High",
        status="Submitted",
        location="Block A, Room 101",
    )
    db.session.add(complaint)
    db.session.flush()
    db.session.add(
        ComplaintHistory(
            complaint_id=complaint.id,
            changed_by=s1.id,
            old_status=None,
            new_status="Submitted",
            remarks="Submitted",
        )
    )
    transition_complaint_status(complaint, admin, "Under Review", "Reviewing")
    assign_complaint_to_staff(complaint, staff1, admin, "Assigned to staff1")
    db.session.commit()

    # Student 2 cannot view Student 1's complaint
    login_as(client, "bob@campus.edu", "StudentPass123")
    assert client.get(f"/student/complaints/{complaint.id}").status_code == 403
    assert client.get(f"/complaints/{complaint.id}").status_code == 403
    logout(client)

    # Staff 2 cannot view complaint assigned to Staff 1
    login_as(client, "staff2@campus.edu", "StaffPass123")
    assert client.get(f"/staff/complaints/{complaint.id}").status_code == 403
    assert client.get(f"/complaints/{complaint.id}").status_code == 403
    logout(client)

    # Staff 1 CAN view assigned complaint
    login_as(client, "staff1@campus.edu", "StaffPass123")
    assert client.get(f"/staff/complaints/{complaint.id}").status_code == 200
