from datetime import date
from flask import Blueprint, render_template
from flask_login import login_required, current_user
from sqlalchemy import func
from app.extensions import db
from app.models.student import Student
from app.models.faculty import Faculty, FacultyAssignment
from app.models.academic import Department, Program, Section
from app.models.attendance import AttendanceSession, AttendanceRecord
from app.utils.attendance_helpers import calculate_attendance_stats, leave_counts_in_denominator

main_bp = Blueprint('main', __name__)


def _count_shortage_students(dept_id=None, threshold=75.0):
    """Count active students currently below attendance threshold across submitted/locked registers."""
    include_leave = leave_counts_in_denominator()
    query = (
        db.session.query(
            Student.id,
            func.sum(db.case((AttendanceRecord.status == 'present', 1), else_=0)).label('p'),
            func.sum(db.case((AttendanceRecord.status == 'absent', 1), else_=0)).label('a'),
            func.sum(db.case((AttendanceRecord.status == 'leave', 1), else_=0)).label('l'),
        )
        .join(AttendanceRecord, AttendanceRecord.student_id == Student.id)
        .join(AttendanceSession, AttendanceSession.id == AttendanceRecord.session_id)
        .filter(
            Student.status == 'active',
            AttendanceSession.status.in_(['submitted', 'locked']),
        )
    )
    if dept_id:
        query = query.join(Program, Student.program_id == Program.id).filter(Program.department_id == dept_id)

    rows = query.group_by(Student.id).all()
    shortage = 0
    for r in rows:
        stats = calculate_attendance_stats(r.p, r.a, r.l, include_leave)
        if stats['percentage'] is not None and stats['percentage'] < threshold:
            shortage += 1
    return shortage


@main_bp.route('/')
@main_bp.route('/dashboard')
@login_required
def dashboard():
    today = date.today()
    my_assignments = []
    dept_name = None

    if current_user.is_faculty() and current_user.faculty_profile:
        fac_id = current_user.faculty_profile.id
        my_assignments = FacultyAssignment.query.filter_by(faculty_id=fac_id).all()
        assigned_pairs = [(a.section_id, a.subject_id) for a in my_assignments]
        dept_id = current_user.faculty_profile.department_id
        dept_name = current_user.faculty_profile.department.name if current_user.faculty_profile.department else None

        active_students = (
            Student.query.join(Program)
            .filter(Student.status == 'active', Program.department_id == dept_id)
            .count()
        )
        active_faculty = len(my_assignments)
        departments = 1

        sess_q = AttendanceSession.query
        if assigned_pairs:
            pair_filters = [
                db.and_(AttendanceSession.section_id == sec_id, AttendanceSession.subject_id == subj_id)
                for sec_id, subj_id in assigned_pairs
            ]
            sess_q = sess_q.filter(db.or_(AttendanceSession.faculty_id == fac_id, *pair_filters))
        else:
            sess_q = sess_q.filter(AttendanceSession.faculty_id == fac_id)

        todays_sessions = sess_q.filter(AttendanceSession.session_date == today).count()
        submitted_today = sess_q.filter(
            AttendanceSession.session_date == today,
            AttendanceSession.status.in_(['submitted', 'locked']),
        ).count()
        recent_sessions = sess_q.order_by(AttendanceSession.created_at.desc()).limit(10).all()
        shortage_count = _count_shortage_students(dept_id=dept_id)

    elif current_user.is_dept_head() and current_user.faculty_profile:
        dept_id = current_user.faculty_profile.department_id
        dept_name = current_user.faculty_profile.department.name if current_user.faculty_profile.department else None
        active_students = Student.query.join(Program).filter(Student.status == 'active', Program.department_id == dept_id).count()
        active_faculty = Faculty.query.filter_by(status='active', department_id=dept_id).count()
        departments = 1
        sess_q = (
            AttendanceSession.query
            .join(Section)
            .join(Program)
            .filter(Program.department_id == dept_id)
        )
        todays_sessions = sess_q.filter(AttendanceSession.session_date == today).count()
        submitted_today = sess_q.filter(
            AttendanceSession.session_date == today,
            AttendanceSession.status.in_(['submitted', 'locked']),
        ).count()
        recent_sessions = sess_q.order_by(AttendanceSession.created_at.desc()).limit(10).all()
        shortage_count = _count_shortage_students(dept_id=dept_id)

    else:
        active_students = Student.query.filter_by(status='active').count()
        active_faculty = Faculty.query.filter_by(status='active').count()
        departments = Department.query.filter_by(active=True).count()
        todays_sessions = AttendanceSession.query.filter_by(session_date=today).count()
        submitted_today = AttendanceSession.query.filter(
            AttendanceSession.session_date == today,
            AttendanceSession.status.in_(['submitted', 'locked']),
        ).count()
        recent_sessions = (
            AttendanceSession.query
            .order_by(AttendanceSession.created_at.desc())
            .limit(10)
            .all()
        )
        shortage_count = _count_shortage_students()

    return render_template(
        'dashboard.html',
        active_students=active_students,
        active_faculty=active_faculty,
        departments=departments,
        todays_sessions=todays_sessions,
        submitted_today=submitted_today,
        recent_sessions=recent_sessions,
        my_assignments=my_assignments,
        dept_name=dept_name,
        shortage_count=shortage_count,
        now=today,
    )

