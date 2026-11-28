from datetime import datetime, timezone
from flask_login import UserMixin
from sqlalchemy import CheckConstraint, UniqueConstraint
from werkzeug.security import check_password_hash, generate_password_hash

from app.extensions import db


def utcnow() -> datetime:
    """Return current naive UTC timestamp for consistent SQLite storage."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


ROLES = ("student", "admin", "staff")

CATEGORIES = (
    "Electrical",
    "Plumbing",
    "Classroom Maintenance",
    "Laboratory Equipment",
    "Internet Connectivity",
    "Cleanliness",
    "Hostel Maintenance",
    "Other",
)

PRIORITIES = ("Low", "Medium", "High", "Urgent")

STATUSES = (
    "Submitted",
    "Under Review",
    "Assigned",
    "In Progress",
    "Resolved",
    "Closed",
    "Rejected",
    "Reopened",
)

VALID_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "Submitted": ("Under Review",),
    "Under Review": ("Assigned", "Rejected"),
    "Assigned": ("In Progress",),
    "In Progress": ("Resolved",),
    "Resolved": ("Closed", "Reopened"),
    "Reopened": ("Assigned", "In Progress"),
    "Closed": (),
    "Rejected": (),
}


class Department(db.Model):
    __tablename__ = "departments"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), unique=True, nullable=False, index=True)
    description = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    staff_members = db.relationship(
        "User",
        back_populates="department",
        foreign_keys="User.department_id",
        lazy="dynamic",
    )
    complaints = db.relationship(
        "Complaint",
        back_populates="department",
        lazy="dynamic",
    )

    def __repr__(self) -> str:
        return f"<Department {self.name}>"


class User(UserMixin, db.Model):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('student', 'admin', 'staff')", name="ck_users_role"),
    )

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(255), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(256), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="student", index=True)
    department_id = db.Column(
        db.Integer,
        db.ForeignKey("departments.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    is_active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    department = db.relationship(
        "Department",
        back_populates="staff_members",
        foreign_keys=[department_id],
    )
    submitted_complaints = db.relationship(
        "Complaint",
        back_populates="student",
        foreign_keys="Complaint.student_id",
        cascade="all, delete-orphan",
        lazy="dynamic",
    )
    staff_assignments = db.relationship(
        "Assignment",
        back_populates="staff",
        foreign_keys="Assignment.staff_id",
        cascade="all, delete-orphan",
        lazy="dynamic",
    )
    notifications = db.relationship(
        "Notification",
        back_populates="user",
        cascade="all, delete-orphan",
        order_by="Notification.created_at.desc()",
        lazy="dynamic",
    )

    def set_password(self, password: str) -> None:
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)

    @property
    def is_admin(self) -> bool:
        return self.role == "admin"

    @property
    def is_staff(self) -> bool:
        return self.role == "staff"

    @property
    def is_student(self) -> bool:
        return self.role == "student"

    def __repr__(self) -> str:
        return f"<User {self.email} ({self.role})>"


class Complaint(db.Model):
    __tablename__ = "complaints"
    __table_args__ = (
        CheckConstraint(
            "priority IN ('Low', 'Medium', 'High', 'Urgent')",
            name="ck_complaints_priority",
        ),
        CheckConstraint(
            "status IN ('Submitted', 'Under Review', 'Assigned', 'In Progress', "
            "'Resolved', 'Closed', 'Rejected', 'Reopened')",
            name="ck_complaints_status",
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    complaint_code = db.Column(db.String(32), unique=True, nullable=False, index=True)
    student_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    department_id = db.Column(
        db.Integer,
        db.ForeignKey("departments.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, nullable=False)
    category = db.Column(db.String(80), nullable=False, index=True)
    priority = db.Column(db.String(20), nullable=False, default="Medium", index=True)
    status = db.Column(db.String(30), nullable=False, default="Submitted", index=True)
    location = db.Column(db.String(200), nullable=False)
    image_filename = db.Column(db.String(255), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)
    updated_at = db.Column(
        db.DateTime, nullable=False, default=utcnow, onupdate=utcnow
    )

    student = db.relationship(
        "User",
        back_populates="submitted_complaints",
        foreign_keys=[student_id],
    )
    department = db.relationship(
        "Department",
        back_populates="complaints",
        foreign_keys=[department_id],
    )
    assignments = db.relationship(
        "Assignment",
        back_populates="complaint",
        cascade="all, delete-orphan",
        order_by="Assignment.assigned_at.desc(), Assignment.id.desc()",
    )
    history = db.relationship(
        "ComplaintHistory",
        back_populates="complaint",
        cascade="all, delete-orphan",
        order_by="ComplaintHistory.created_at.asc(), ComplaintHistory.id.asc()",
    )
    feedback_items = db.relationship(
        "Feedback",
        back_populates="complaint",
        cascade="all, delete-orphan",
    )

    @property
    def current_assignment(self):
        if self.id is None:
            return self.assignments[0] if self.assignments else None
        return (
            Assignment.query.filter_by(complaint_id=self.id)
            .order_by(Assignment.assigned_at.desc(), Assignment.id.desc())
            .first()
        )

    @property
    def assigned_staff(self):
        assignment = self.current_assignment
        return assignment.staff if assignment else None

    @property
    def student_feedback(self):
        for fb in self.feedback_items:
            if fb.student_id == self.student_id:
                return fb
        return None

    def can_transition_to(self, target_status: str) -> bool:
        return target_status in VALID_TRANSITIONS.get(self.status, ())

    def __repr__(self) -> str:
        return f"<Complaint {self.complaint_code} [{self.status}]>"


class Assignment(db.Model):
    __tablename__ = "assignments"

    id = db.Column(db.Integer, primary_key=True)
    complaint_id = db.Column(
        db.Integer,
        db.ForeignKey("complaints.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    staff_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    assigned_by = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    assigned_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)

    complaint = db.relationship("Complaint", back_populates="assignments")
    staff = db.relationship(
        "User", back_populates="staff_assignments", foreign_keys=[staff_id]
    )
    assigner = db.relationship("User", foreign_keys=[assigned_by])

    def __repr__(self) -> str:
        return f"<Assignment complaint={self.complaint_id} staff={self.staff_id}>"


class ComplaintHistory(db.Model):
    __tablename__ = "complaint_history"

    id = db.Column(db.Integer, primary_key=True)
    complaint_id = db.Column(
        db.Integer,
        db.ForeignKey("complaints.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    changed_by = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    old_status = db.Column(db.String(30), nullable=True)
    new_status = db.Column(db.String(30), nullable=False)
    remarks = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)

    complaint = db.relationship("Complaint", back_populates="history")
    actor = db.relationship("User", foreign_keys=[changed_by])

    def __repr__(self) -> str:
        return (
            f"<ComplaintHistory {self.complaint_id}: "
            f"{self.old_status} -> {self.new_status}>"
        )


class Notification(db.Model):
    __tablename__ = "notifications"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    complaint_id = db.Column(
        db.Integer,
        db.ForeignKey("complaints.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    message = db.Column(db.Text, nullable=False)
    is_read = db.Column(db.Boolean, nullable=False, default=False, index=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow, index=True)

    user = db.relationship("User", back_populates="notifications")
    complaint = db.relationship("Complaint")

    def __repr__(self) -> str:
        return f"<Notification user={self.user_id} read={self.is_read}>"


class Feedback(db.Model):
    __tablename__ = "feedback"
    __table_args__ = (
        UniqueConstraint(
            "complaint_id", "student_id", name="uq_feedback_complaint_student"
        ),
        CheckConstraint("rating >= 1 AND rating <= 5", name="ck_feedback_rating"),
    )

    id = db.Column(db.Integer, primary_key=True)
    complaint_id = db.Column(
        db.Integer,
        db.ForeignKey("complaints.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    student_id = db.Column(
        db.Integer,
        db.ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    rating = db.Column(db.Integer, nullable=False)
    comments = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    complaint = db.relationship("Complaint", back_populates="feedback_items")
    student = db.relationship("User")

    def __repr__(self) -> str:
        return f"<Feedback complaint={self.complaint_id} rating={self.rating}>"
