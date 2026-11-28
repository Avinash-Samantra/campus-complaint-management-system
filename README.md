# Campus Complaint Management System (CCMS)

A full-stack web application built with **Flask**, **SQLAlchemy**, **SQLite**, **Bootstrap 5**, and **Chart.js** for managing campus infrastructure and service complaints across three roles: **Students**, **Administrators**, and **Staff**.

---

## Features

- **Role-Based Access Control (RBAC)**
  - **Students:** Self-register, submit complaints with optional photo evidence, search/filter personal complaints, view live status timelines and remarks, reopen or close resolved complaints, and submit post-resolution feedback & ratings.
  - **Administrators:** View live analytics dashboards (Chart.js), triage and prioritize complaints, assign/reassign complaints to departments and staff while retaining full assignment history, manage user accounts (create staff, activate/deactivate accounts), manage departments, and generate printable reports with average resolution time and monthly trends.
  - **Staff:** View prioritized assigned workload, inspect descriptions and uploaded evidence, post progress updates, mark complaints resolved, and review completed work.
- **Strict Workflow Enforcement**
  - Backend-validated transitions: `Submitted → Under Review → Assigned → In Progress → Resolved → Closed`, plus `Under Review → Rejected` and `Resolved → Reopened → Assigned / In Progress`.
  - Automatic audit history (`ComplaintHistory`) and in-app notifications (`Notification`) on workflow events.
- **Application Security**
  - Werkzeug PBKDF2 password hashing, Flask-Login session protection (`HttpOnly`, `SameSite=Lax`), Flask-WTF CSRF protection on all forms and state-changing `POST` actions (including logout), object-level ownership/assignment authorization checks, SQLite foreign-key enforcement, and strict 2 MB image upload validation (extension allowlist, magic-byte check, Pillow re-encoding, randomized UUID filenames, auth-gated retrieval).

---

## Technology Stack

- **Backend:** Python 3.11+, Flask, Flask-SQLAlchemy, Flask-Login, Flask-WTF, Werkzeug, python-dotenv, Pillow
- **Database:** SQLite with SQLAlchemy ORM (`PRAGMA foreign_keys=ON`)
- **Frontend:** HTML5, CSS3, JavaScript, Bootstrap 5, Chart.js, Lucide Icons
- **Testing:** pytest

---

## Folder Structure

```text
campus_complaint_system/
├── run.py
├── config.py
├── requirements.txt
├── .env.example
├── .gitignore
├── README.md
├── app/
│   ├── __init__.py
│   ├── extensions.py
│   ├── models.py
│   ├── decorators.py
│   ├── auth/
│   ├── student/
│   ├── admin/
│   ├── staff/
│   ├── complaints/
│   ├── notifications/
│   ├── utils/
│   ├── templates/
│   └── static/
├── instance/
└── tests/
```

---

## Installation & Local Setup (Windows PowerShell)

### 1. Navigate to the project directory

```powershell
cd campus_complaint_system
```

### 2. Create and activate a virtual environment

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### 3. Install dependencies

```powershell
pip install -r requirements.txt
```

### 4. Configure environment variables

Copy `.env.example` to `.env` and set a strong `SECRET_KEY` (and optionally your initial administrator credentials):

```powershell
Copy-Item .env.example .env
```

Generate a random secret key if needed:

```powershell
python -c "import secrets; print(secrets.token_hex(32))"
```

Update `.env`:

```ini
FLASK_APP=run.py
FLASK_ENV=development
SECRET_KEY=<your-generated-64-char-hex-key>
DATABASE_URL=sqlite:///ccms.db
SESSION_COOKIE_SECURE=False
ADMIN_NAME=Campus Administrator
ADMIN_EMAIL=admin@campus.edu
ADMIN_PASSWORD=<choose-a-strong-password>
```

### 5. Initialize the database and administrator account

```powershell
flask init-db
```

If you left `ADMIN_PASSWORD` blank in `.env`, create an administrator interactively without putting credentials in files:

```powershell
flask create-admin
```

### 6. (Optional) Seed demonstration data

To populate sample departments, demonstration staff accounts, and sample demo complaints (prompting for a demo password):

```powershell
flask seed-demo
```

> **Student Accounts:** Public self-registration is available at `/auth/register` and always creates a `student` role account.

---

## Running the Application

Start the local Flask development server:

```powershell
python run.py
```

Open your browser to: **http://127.0.0.1:5000**

---

## Running Automated Tests

Execute the full `pytest` suite:

```powershell
pytest -v
```

---

## Demo Accounts (Only if `flask seed-demo` was run)

- **Student:** `student.demo@campus.edu` (password: the password you entered during `flask seed-demo`)
- **Staff (Electrical):** `staff.electrical@campus.edu`
- **Staff (IT):** `staff.it@campus.edu`
- **Staff (Plumbing):** `staff.plumbing@campus.edu`
- **Admin:** Configured via `ADMIN_EMAIL` / `flask create-admin`

---

## Troubleshooting

- **PowerShell script execution policy blocks `.venv\Scripts\Activate.ps1`:**
  Run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` or invoke Python directly via `.\.venv\Scripts\python.exe`.
- **`CSRF token missing` errors on form submission:**
  Ensure cookies are enabled in your browser and you are accessing `http://127.0.0.1:5000` consistently (not mixing `localhost` and `127.0.0.1` across redirects).
- **Image upload rejected:**
  Only `.jpg`, `.jpeg`, and `.png` files under 2 MB with valid image headers are accepted.
