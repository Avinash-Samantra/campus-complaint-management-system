import io
import os
import re
import tempfile
import pytest
from PIL import Image

from app import create_app
from app.extensions import db
from app.models import Department, User


@pytest.fixture
def app():
    with tempfile.TemporaryDirectory() as upload_dir:
        test_app = create_app("testing")
        test_app.config.update(
            UPLOAD_FOLDER=upload_dir,
            SERVER_NAME="localhost",
        )
        with test_app.app_context():
            db.create_all()
            yield test_app
            db.session.remove()
            db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()


def extract_csrf_token(response_data: bytes) -> str:
    html = response_data.decode("utf-8", errors="ignore")
    match = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', html)
    if not match:
        raise AssertionError("CSRF token not found in response HTML.")
    return match.group(1)


def login_as(client, email: str, password: str):
    resp = client.get("/auth/login")
    token = extract_csrf_token(resp.data)
    return client.post(
        "/auth/login",
        data={"csrf_token": token, "email": email, "password": password},
        follow_redirects=True,
    )


def logout(client):
    resp = client.get("/")
    if resp.status_code in (301, 302):
        resp = client.get(resp.headers["Location"])
    token = extract_csrf_token(resp.data)
    return client.post("/auth/logout", data={"csrf_token": token}, follow_redirects=True)


def make_png_bytes(size=(20, 20), color=(23, 37, 84)) -> bytes:
    buf = io.BytesIO()
    img = Image.new("RGB", size, color=color)
    img.save(buf, format="PNG")
    buf.seek(0)
    return buf.getvalue()


@pytest.fixture
def seeded_users(app):
    dept = Department(name="Electrical & Power", description="Campus electrical")
    dept2 = Department(name="IT & Networking", description="Campus network")
    db.session.add_all([dept, dept2])
    db.session.flush()

    admin = User(name="Admin User", email="admin@campus.edu", role="admin", is_active=True)
    admin.set_password("AdminPass123")

    student1 = User(name="Alice Student", email="alice@campus.edu", role="student", is_active=True)
    student1.set_password("StudentPass123")

    student2 = User(name="Bob Student", email="bob@campus.edu", role="student", is_active=True)
    student2.set_password("StudentPass123")

    staff1 = User(
        name="Staff One",
        email="staff1@campus.edu",
        role="staff",
        department_id=dept.id,
        is_active=True,
    )
    staff1.set_password("StaffPass123")

    staff2 = User(
        name="Staff Two",
        email="staff2@campus.edu",
        role="staff",
        department_id=dept2.id,
        is_active=True,
    )
    staff2.set_password("StaffPass123")

    db.session.add_all([admin, student1, student2, staff1, staff2])
    db.session.commit()

    return {
        "dept": dept,
        "dept2": dept2,
        "admin": admin,
        "student1": student1,
        "student2": student2,
        "staff1": staff1,
        "staff2": staff2,
    }
