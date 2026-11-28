import os
import click
from flask import Flask, redirect, render_template, url_for
from flask_login import current_user
from werkzeug.middleware.proxy_fix import ProxyFix

from config import config_by_name
from app.extensions import csrf, db, login_manager
from app.models import (
    Complaint,
    ComplaintHistory,
    Department,
    Notification,
    User,
)
from app.utils.helpers import PRIORITY_META, STATUS_META, role_home_endpoint
from app.utils.validators import is_valid_email, normalize_email, validate_password_strength

DEFAULT_DEPARTMENTS = [
    ("Electrical & Power", "Campus electrical wiring, lighting, backup power, and outlets."),
    ("Plumbing & Waterworks", "Water supply, drainage, restrooms, and pipe maintenance."),
    ("Facilities & Classrooms", "Classroom furniture, projectors, doors, windows, and HVAC."),
    ("IT & Networking", "Campus Wi-Fi, wired LAN ports, routers, and lab internet access."),
    ("Laboratory Services", "Scientific instruments, computer lab hardware, and safety gear."),
    ("Sanitation & Housekeeping", "General cleanliness, waste collection, and common areas."),
    ("Hostel Administration", "Student residence rooms, common rooms, and hostel utilities."),
]


def create_app(config_name: str | None = None) -> Flask:
    """Application factory for the Campus Complaint Management System."""
    if config_name is None:
        config_name = os.environ.get("FLASK_ENV", "development")

    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(config_by_name.get(config_name, config_by_name["development"]))
    if not app.debug and not app.testing:
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

    os.makedirs(app.instance_path, exist_ok=True)
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

    # Initialize extensions
    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)

    @login_manager.user_loader
    def load_user(user_id: str):
        try:
            user = db.session.get(User, int(user_id))
            if user and user.is_active:
                return user
        except (TypeError, ValueError):
            pass
        return None

    # Register blueprints
    from app.auth import auth_bp
    from app.student import student_bp
    from app.admin import admin_bp
    from app.staff import staff_bp
    from app.complaints import complaints_bp
    from app.notifications import notifications_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(student_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(staff_bp)
    app.register_blueprint(complaints_bp)
    app.register_blueprint(notifications_bp)

    # Landing route
    @app.route("/")
    def index():
        if current_user.is_authenticated:
            return redirect(url_for(role_home_endpoint(current_user.role)))
        return redirect(url_for("auth.login"))

    # Register Jinja globals so imported macros always have access
    app.jinja_env.globals["STATUS_META"] = STATUS_META
    app.jinja_env.globals["PRIORITY_META"] = PRIORITY_META

    # Template context helpers
    @app.context_processor
    def inject_ui_context():
        unread_count = 0
        recent_unread = []
        if current_user.is_authenticated:
            unread_count = Notification.query.filter_by(
                user_id=current_user.id, is_read=False
            ).count()
            recent_unread = (
                Notification.query.filter_by(user_id=current_user.id)
                .order_by(Notification.created_at.desc(), Notification.id.desc())
                .limit(5)
                .all()
            )
        return {
            "STATUS_META": STATUS_META,
            "PRIORITY_META": PRIORITY_META,
            "unread_notifications_count": unread_count,
            "navbar_notifications": recent_unread,
        }

    # Error handlers
    @app.errorhandler(403)
    def forbidden(_err):
        return render_template("errors/403.html"), 403

    @app.errorhandler(404)
    def not_found(_err):
        return render_template("errors/404.html"), 404

    @app.errorhandler(413)
    def payload_too_large(_err):
        return render_template("errors/413.html"), 413

    @app.errorhandler(500)
    def internal_error(_err):
        db.session.rollback()
        return render_template("errors/500.html"), 500

    # CLI commands for safe DB setup and seeding
    _register_cli_commands(app)

    return app


def _register_cli_commands(app: Flask) -> None:
    @app.cli.command("init-db")
    def init_db_command():
        """Create database tables, default departments, and env-configured admin if provided."""
        db.create_all()
        created_depts = 0
        for name, desc in DEFAULT_DEPARTMENTS:
            if not Department.query.filter_by(name=name).first():
                db.session.add(Department(name=name, description=desc))
                created_depts += 1

        admin_email = normalize_email(os.environ.get("ADMIN_EMAIL"))
        admin_password = os.environ.get("ADMIN_PASSWORD") or ""
        admin_name = (os.environ.get("ADMIN_NAME") or "System Administrator").strip()

        if admin_email and admin_password:
            if not User.query.filter_by(email=admin_email).first():
                ok_pw, msg = validate_password_strength(admin_password)
                if not ok_pw:
                    raise click.ClickException(f"ADMIN_PASSWORD invalid: {msg}")
                admin = User(
                    name=admin_name,
                    email=admin_email,
                    role="admin",
                    is_active=True,
                )
                admin.set_password(admin_password)
                db.session.add(admin)
                click.echo(f"Created initial administrator: {admin_email}")
        elif not User.query.filter_by(role="admin").first():
            click.echo(
                "No admin account created yet. Run `flask create-admin` or set "
                "ADMIN_EMAIL and ADMIN_PASSWORD in your .env file."
            )

        db.session.commit()
        click.echo(f"Database initialized. Added {created_depts} default department(s).")

    @app.cli.command("create-admin")
    @click.option("--name", prompt="Administrator full name", default="System Administrator")
    @click.option("--email", prompt="Administrator email")
    @click.option(
        "--password",
        prompt=True,
        hide_input=True,
        confirmation_prompt=True,
        help="Administrator password (min 8 chars, letters + numbers).",
    )
    def create_admin_command(name: str, email: str, password: str):
        """Create an administrator account securely from the command line."""
        db.create_all()
        clean_email = normalize_email(email)
        if not is_valid_email(clean_email):
            raise click.ClickException("Invalid email format.")
        ok_pw, msg = validate_password_strength(password)
        if not ok_pw:
            raise click.ClickException(msg)
        if User.query.filter_by(email=clean_email).first():
            raise click.ClickException(f"User with email {clean_email} already exists.")

        admin = User(
            name=name.strip(),
            email=clean_email,
            role="admin",
            is_active=True,
        )
        admin.set_password(password)
        db.session.add(admin)
        db.session.commit()
        click.echo(f"Administrator account created for {clean_email}.")

    @app.cli.command("seed-demo")
    @click.option(
        "--password",
        envvar="DEMO_USER_PASSWORD",
        prompt="Password for demo staff/student accounts",
        hide_input=True,
        confirmation_prompt=True,
    )
    def seed_demo_command(password: str):
        """Populate optional demonstration staff, student, and sample complaint records."""
        ok_pw, msg = validate_password_strength(password)
        if not ok_pw:
            raise click.ClickException(msg)

        db.create_all()
        for name, desc in DEFAULT_DEPARTMENTS:
            if not Department.query.filter_by(name=name).first():
                db.session.add(Department(name=name, description=desc))
        db.session.flush()

        elec_dept = Department.query.filter_by(name="Electrical & Power").first()
        it_dept = Department.query.filter_by(name="IT & Networking").first()
        plumb_dept = Department.query.filter_by(name="Plumbing & Waterworks").first()

        demo_staff_specs = [
            ("Rohan Verma (Demo Staff)", "staff.electrical@campus.edu", elec_dept),
            ("Priya Nair (Demo Staff)", "staff.it@campus.edu", it_dept),
            ("Arjun Mehta (Demo Staff)", "staff.plumbing@campus.edu", plumb_dept),
        ]
        for s_name, s_email, s_dept in demo_staff_specs:
            if not User.query.filter_by(email=s_email).first():
                staff = User(
                    name=s_name,
                    email=s_email,
                    role="staff",
                    department_id=s_dept.id if s_dept else None,
                    is_active=True,
                )
                staff.set_password(password)
                db.session.add(staff)

        demo_student_email = "student.demo@campus.edu"
        demo_student = User.query.filter_by(email=demo_student_email).first()
        if not demo_student:
            demo_student = User(
                name="Ananya Sharma (Demo Student)",
                email=demo_student_email,
                role="student",
                is_active=True,
            )
            demo_student.set_password(password)
            db.session.add(demo_student)
            db.session.flush()

        if Complaint.query.count() == 0:
            c1 = Complaint(
                complaint_code="CCMS-DEMO-0001",
                student_id=demo_student.id,
                department_id=it_dept.id if it_dept else None,
                title="[Demo] Intermittent Wi-Fi drops in Science Block 3rd floor",
                description="Wireless connectivity disconnects repeatedly during afternoon lab sessions near Room 304.",
                category="Internet Connectivity",
                priority="High",
                status="Under Review",
                location="Science Block, Room 304",
            )
            c2 = Complaint(
                complaint_code="CCMS-DEMO-0002",
                student_id=demo_student.id,
                department_id=elec_dept.id if elec_dept else None,
                title="[Demo] Flickering overhead lights in Lecture Hall B",
                description="Two LED ceiling panels near the front projector screen flicker continuously.",
                category="Electrical",
                priority="Medium",
                status="Submitted",
                location="Academic Wing, Lecture Hall B",
            )
            db.session.add_all([c1, c2])
            db.session.flush()
            db.session.add_all(
                [
                    ComplaintHistory(
                        complaint_id=c1.id,
                        changed_by=demo_student.id,
                        old_status=None,
                        new_status="Submitted",
                        remarks="Demonstration record submitted.",
                    ),
                    ComplaintHistory(
                        complaint_id=c1.id,
                        changed_by=demo_student.id,
                        old_status="Submitted",
                        new_status="Under Review",
                        remarks="Moved to review for demonstration.",
                    ),
                    ComplaintHistory(
                        complaint_id=c2.id,
                        changed_by=demo_student.id,
                        old_status=None,
                        new_status="Submitted",
                        remarks="Demonstration record submitted.",
                    ),
                ]
            )

        db.session.commit()
        click.echo("Optional demonstration data seeded successfully.")
