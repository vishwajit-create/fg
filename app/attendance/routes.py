from datetime import date, datetime, timezone
from flask import Blueprint, render_template, redirect, url_for, flash, request, abort
from flask_login import login_required, current_user
from app.extensions import db
from app.models.attendance import AttendanceSession, AttendanceRecord
from app.models.faculty import Faculty, FacultyAssignment
from app.models.student import Student, Enrollment
from app.models.academic import Section, Subject, Program
from app.utils.decorators import faculty_or_admin_required, admin_required
from app.utils.audit import log_action

attendance_bp = Blueprint('attendance', __name__, url_prefix='/attendance')


def _faculty_has_session_access(user, session):
    """Return True if user is allowed to view/mark the given attendance session."""
    if user.is_admin():
        return True
    if user.is_dept_head():
        if not user.faculty_profile:
            return True
        sec_dept = session.section.program.department_id if session.section and session.section.program else None
        return sec_dept == user.faculty_profile.department_id
    if user.is_faculty() and user.faculty_profile:
        fac_id = user.faculty_profile.id
        if session.faculty_id == fac_id:
            return True
        return FacultyAssignment.query.filter_by(
            faculty_id=fac_id,
            section_id=session.section_id,
            subject_id=session.subject_id,
        ).first() is not None
    return False


@attendance_bp.route('/')
@login_required
@faculty_or_admin_required
def index():
    """Show the register selection form."""
    recent_query = AttendanceSession.query

    if current_user.is_admin():
        assignments = FacultyAssignment.query.all()
    elif current_user.is_dept_head():
        if current_user.faculty_profile:
            dept_id = current_user.faculty_profile.department_id
            assignments = (
                FacultyAssignment.query
                .join(Section)
                .join(Program)
                .filter(Program.department_id == dept_id)
                .all()
            )
            recent_query = (
                recent_query
                .join(Section)
                .join(Program)
                .filter(Program.department_id == dept_id)
            )
        else:
            assignments = FacultyAssignment.query.all()
    else:
        if current_user.faculty_profile:
            fac_id = current_user.faculty_profile.id
            assignments = FacultyAssignment.query.filter_by(faculty_id=fac_id).all()
            assigned_pairs = [(a.section_id, a.subject_id) for a in assignments]
            if assigned_pairs:
                pair_filters = [
                    db.and_(AttendanceSession.section_id == sec_id, AttendanceSession.subject_id == subj_id)
                    for sec_id, subj_id in assigned_pairs
                ]
                recent_query = recent_query.filter(
                    db.or_(AttendanceSession.faculty_id == fac_id, *pair_filters)
                )
            else:
                recent_query = recent_query.filter(AttendanceSession.faculty_id == fac_id)
        else:
            flash('No teaching assignments linked to your account. Please contact an administrator.', 'warning')
            assignments = []
            recent_query = recent_query.filter(db.false())

    recent = (
        recent_query
        .order_by(AttendanceSession.session_date.desc(), AttendanceSession.created_at.desc())
        .limit(20)
        .all()
    )
    return render_template('attendance/index.html', assignments=assignments, recent=recent, today=date.today())



@attendance_bp.route('/open', methods=['GET', 'POST'])
@login_required
@faculty_or_admin_required
def open_register():
    """Open or create a register for a section/subject/date."""
    assignment_id = request.args.get('assignment_id', type=int)
    session_date_str = request.args.get('session_date', str(date.today()))
    session_label = request.args.get('session_label', '1')

    try:
        session_date = date.fromisoformat(session_date_str)
    except ValueError:
        flash('Invalid date format.', 'danger')
        return redirect(url_for('attendance.index'))

    if assignment_id:
        assignment = FacultyAssignment.query.get_or_404(assignment_id)
    else:
        flash('Please select a teaching assignment.', 'warning')
        return redirect(url_for('attendance.index'))

    # Security: faculty can only open their own assignments
    if current_user.is_faculty():
        if not current_user.faculty_profile or assignment.faculty_id != current_user.faculty_profile.id:
            flash('You are not authorised to open this register.', 'danger')
            return redirect(url_for('attendance.index'))

    # Find or create the attendance session
    session = AttendanceSession.query.filter_by(
        section_id=assignment.section_id,
        subject_id=assignment.subject_id,
        session_date=session_date,
        session_label=session_label,
    ).first()

    if not session:
        session = AttendanceSession(
            section_id=assignment.section_id,
            subject_id=assignment.subject_id,
            faculty_id=assignment.faculty_id,
            session_date=session_date,
            session_label=session_label,
            status='draft',
        )
        db.session.add(session)
        db.session.commit()

    return redirect(url_for('attendance.mark', session_id=session.id))


@attendance_bp.route('/session/<int:session_id>/mark', methods=['GET', 'POST'])
@login_required
@faculty_or_admin_required
def mark(session_id):
    """Display and save the attendance register."""
    session = AttendanceSession.query.get_or_404(session_id)

    # Authorisation: faculty / dept_head only for their permitted sessions
    if not _faculty_has_session_access(current_user, session):
        flash('You are not authorised to mark this register.', 'danger')
        return redirect(url_for('attendance.index'))

    if session.status == 'locked' and not current_user.is_admin():
        flash('This register is locked. Contact an administrator to make corrections.', 'warning')
        return redirect(url_for('attendance.view', session_id=session_id))

    # Fetch students eligible to attend:
    # 1. Directly enrolled in this section
    # 2. Or registered under the same program or department (e.g. CSE branch students can attend any CSE class/program)
    enrolled_student_ids = [
        e.student_id for e in Enrollment.query.filter_by(section_id=session.section_id, status='active').all()
    ]
    
    # Get program and department IDs for the current class/section
    prog_id = session.section.program_id if session.section else None
    dept_id = session.section.program.department_id if session.section and session.section.program else None

    # Query students: directly enrolled, or in same program, or in same branch/department
    candidate_query = Student.query.filter(Student.status == 'active')
    
    conditions = []
    if enrolled_student_ids:
        conditions.append(Student.id.in_(enrolled_student_ids))
    if prog_id:
        conditions.append(Student.program_id == prog_id)
    if dept_id:
        conditions.append(Student.program.has(department_id=dept_id))
    
    if conditions:
        students = candidate_query.filter(db.or_(*conditions)).order_by(Student.roll_number).all()
    else:
        students = candidate_query.order_by(Student.roll_number).all()

    # Fetch existing records
    existing = {r.student_id: r for r in session.records.all()}

    if request.method == 'POST':
        if session.status in ('submitted', 'locked') and not current_user.is_admin():
            flash('Only administrators can correct a submitted or locked register.', 'danger')
            return redirect(url_for('attendance.view', session_id=session_id))

        is_correction = session.status in ('submitted', 'locked')
        correction_reason = request.form.get('correction_reason', '').strip()
        if is_correction and not correction_reason:
            flash('Please provide a correction reason before saving.', 'danger')
            return render_template('attendance/mark.html', session=session,
                                   students=students, existing=existing)

        parsed_statuses = {}
        for student in students:
            status = request.form.get(f'status_{student.id}', '').strip()
            if status not in ('present', 'absent', 'leave'):
                flash(f'Invalid status for {student.full_name}.', 'danger')
                return render_template('attendance/mark.html', session=session,
                                       students=students, existing=existing)
            parsed_statuses[student.id] = status

        with db.session.begin_nested():
            for student in students:
                status = parsed_statuses[student.id]
                record = existing.get(student.id)
                if record:
                    if is_correction and record.status != status:
                        old_status = record.status
                        record.correction_note = f'Changed from {old_status} to {status}. Reason: {correction_reason}'
                    record.status = status
                    record.marked_by = current_user.id
                    record.marked_at = datetime.now(timezone.utc)
                else:
                    record = AttendanceRecord(
                        session_id=session.id,
                        student_id=student.id,
                        status=status,
                        marked_by=current_user.id,
                    )
                    db.session.add(record)

            if 'submit' in request.form:
                if session.status != 'locked':
                    session.status = 'submitted'
                session.submitted_at = datetime.now(timezone.utc)

            action_name = 'correct_attendance' if is_correction else ('submit_attendance' if 'submit' in request.form else 'save_draft')
            log_action(current_user.id, action_name,
                       'attendance_session', session.id,
                       f'Session {session.session_date} section={session.section_id}'
                       + (f' reason={correction_reason}' if is_correction else ''))

        db.session.commit()

        if 'submit' in request.form:
            flash('Attendance register submitted successfully.', 'success')
            return redirect(url_for('attendance.view', session_id=session_id))
        else:
            flash('Draft saved.', 'info')
            return redirect(url_for('attendance.mark', session_id=session_id))

    return render_template('attendance/mark.html', session=session,
                           students=students, existing=existing)


@attendance_bp.route('/session/<int:session_id>/view')
@login_required
@faculty_or_admin_required
def view(session_id):
    session = AttendanceSession.query.get_or_404(session_id)
    if not _faculty_has_session_access(current_user, session):
        abort(403)
    records = {r.student_id: r for r in session.records.all()}
    can_mark = _faculty_has_session_access(current_user, session)
    return render_template('attendance/view.html', session=session, records=records, can_mark=can_mark)


@attendance_bp.route('/session/<int:session_id>/lock', methods=['POST'])
@login_required
@admin_required
def lock_session(session_id):
    session = AttendanceSession.query.get_or_404(session_id)
    session.status = 'locked'
    log_action(current_user.id, 'lock', 'attendance_session', session.id,
               f'Locked session {session.session_date}')
    db.session.commit()
    flash('Register locked.', 'success')
    return redirect(url_for('attendance.view', session_id=session_id))


@attendance_bp.route('/session/<int:session_id>/delete', methods=['POST'])
@login_required
@faculty_or_admin_required
def delete_session(session_id):
    session = AttendanceSession.query.get_or_404(session_id)
    if not _faculty_has_session_access(current_user, session):
        abort(403)
    if session.status != 'draft' and not current_user.is_super_admin():
        flash('Only draft registers can be deleted. Contact Super Admin for submitted/locked registers.', 'danger')
        return redirect(url_for('attendance.view', session_id=session_id))

    info = f'{session.session_date} ({session.subject.code if session.subject else session.subject_id})'
    log_action(current_user.id, 'delete', 'attendance_session', session.id,
               f'Deleted attendance register {info}')
    db.session.delete(session)
    db.session.commit()
    flash(f'Attendance register for {info} deleted.', 'success')
    return redirect(url_for('attendance.index'))
