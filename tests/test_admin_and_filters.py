from app.extensions import db
from app.models import Complaint, Department, User
from tests.conftest import extract_csrf_token, login_as, logout


def test_admin_user_and_department_management(client, app, seeded_users):
    login_as(client, "admin@campus.edu", "AdminPass123")

    # Dashboard & Reports render with real DB data
    dash = client.get("/admin/dashboard")
    assert dash.status_code == 200
    assert b"System Overview" in dash.data

    reports = client.get("/admin/reports")
    assert reports.status_code == 200
    assert b"Campus Complaint Analytics Report" in reports.data

    # Create a new department
    depts_page = client.get("/admin/departments")
    token = extract_csrf_token(depts_page.data)
    create_dept = client.post(
        "/admin/departments",
        data={"csrf_token": token, "name": "Library Services", "description": "Library maintenance"},
        follow_redirects=True,
    )
    assert create_dept.status_code == 200
    assert b"Library Services" in create_dept.data
    new_dept = Department.query.filter_by(name="Library Services").first()
    assert new_dept is not None

    # Create a new staff account assigned to the new department
    staff_form = client.get("/admin/users/create-staff")
    token = extract_csrf_token(staff_form.data)
    create_staff = client.post(
        "/admin/users/create-staff",
        data={
            "csrf_token": token,
            "name": "Library Staff",
            "email": "lib.staff@campus.edu",
            "department_id": str(new_dept.id),
            "password": "StaffUser123",
        },
        follow_redirects=True,
    )
    assert create_staff.status_code == 200
    staff_user = User.query.filter_by(email="lib.staff@campus.edu").first()
    assert staff_user is not None
    assert staff_user.role == "staff"
    assert staff_user.department_id == new_dept.id

    # Admin cannot deactivate self
    admin = seeded_users["admin"]
    users_page = client.get("/admin/users")
    token = extract_csrf_token(users_page.data)
    self_toggle = client.post(
        f"/admin/users/{admin.id}/toggle-active",
        data={"csrf_token": token},
    )
    assert self_toggle.status_code == 400
    db.session.refresh(admin)
    assert admin.is_active is True

    # Admin can deactivate another user
    toggle_staff = client.post(
        f"/admin/users/{staff_user.id}/toggle-active",
        data={"csrf_token": token},
        follow_redirects=True,
    )
    assert toggle_staff.status_code == 200
    db.session.refresh(staff_user)
    assert staff_user.is_active is False

    # Active user cannot be deleted before deactivation
    student1 = seeded_users["student1"]
    del_active = client.post(
        f"/admin/users/{student1.id}/delete",
        data={"csrf_token": token},
    )
    assert del_active.status_code == 400
    assert db.session.get(User, student1.id) is not None

    # Deactivated non-admin user can be deleted
    del_inactive = client.post(
        f"/admin/users/{staff_user.id}/delete",
        data={"csrf_token": token},
        follow_redirects=True,
    )
    assert del_inactive.status_code == 200
    assert db.session.get(User, staff_user.id) is None


def test_admin_http_triage_rejection_and_search_filters(client, app, seeded_users):
    # Student submits two complaints
    login_as(client, "alice@campus.edu", "StudentPass123")
    page = client.get("/student/complaints/new")
    token = extract_csrf_token(page.data)
    client.post(
        "/student/complaints/new",
        data={
            "csrf_token": token,
            "title": "AC failure in Seminar Hall",
            "category": "Classroom Maintenance",
            "priority": "High",
            "location": "Seminar Hall 1",
            "description": "Air conditioning unit does not cool during afternoon lectures.",
        },
        follow_redirects=True,
    )
    client.post(
        "/student/complaints/new",
        data={
            "csrf_token": token,
            "title": "Dustbins overflowing near cafeteria",
            "category": "Cleanliness",
            "priority": "Low",
            "location": "Central Cafeteria",
            "description": "Bins near the west exit have not been cleared since morning.",
        },
        follow_redirects=True,
    )

    # Student search & filter actually filters
    filtered = client.get("/student/complaints?q=Seminar&priority=High")
    assert b"AC failure in Seminar Hall" in filtered.data
    assert b"Dustbins overflowing" not in filtered.data
    logout(client)

    # Admin filters and rejects one complaint through HTTP routes
    login_as(client, "admin@campus.edu", "AdminPass123")
    admin_filtered = client.get("/admin/complaints?category=Cleanliness")
    html = admin_filtered.data.decode("utf-8")
    table_section = html.split("<tbody>", 1)[1].split("</tbody>", 1)[0]
    assert "Dustbins overflowing" in table_section
    assert "AC failure in Seminar Hall" not in table_section

    c_ac = Complaint.query.filter_by(title="AC failure in Seminar Hall").first()
    detail = client.get(f"/admin/complaints/{c_ac.id}")
    token = extract_csrf_token(detail.data)

    # Attempting to reject directly from Submitted (bypassing Under Review) must fail with 400
    bad_reject = client.post(
        f"/admin/complaints/{c_ac.id}/status",
        data={"csrf_token": token, "status": "Rejected", "remarks": "Invalid jump"},
    )
    assert bad_reject.status_code == 400

    # Valid transition: Submitted -> Under Review -> Rejected
    review_resp = client.post(
        f"/admin/complaints/{c_ac.id}/status",
        data={"csrf_token": token, "status": "Under Review", "remarks": "Checking AC unit"},
        follow_redirects=True,
    )
    assert review_resp.status_code == 200

    token = extract_csrf_token(review_resp.data)
    reject_resp = client.post(
        f"/admin/complaints/{c_ac.id}/status",
        data={"csrf_token": token, "status": "Rejected", "remarks": "Duplicate request"},
        follow_redirects=True,
    )
    assert reject_resp.status_code == 200
    db.session.refresh(c_ac)
    assert c_ac.status == "Rejected"
