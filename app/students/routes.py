import csv
import io
from datetime import date
from flask import Blueprint, render_template, redirect, url_for, flash, request, send_file
from flask_login import login_required, current_user
from sqlalchemy import func
from app.extensions import db
from app.models.student import Student, Enrollment
from app.models.academic import Program, Section, Subject
from app.models.attendance import AttendanceRecord, AttendanceSession
from app.utils.decorators import admin_required, super_admin_required
from app.utils.audit import log_action
from app.utils.attendance_helpers import calculate_attendance_stats, leave_counts_in_denominator
from app.utils.csv_export import generate_csv
from app.students.forms import StudentForm, StudentImportForm

students_bp = Blueprint('students', __name__, url_prefix='/students')


@students_bp.route('/')
@login_required
def index():
    page = request.args.get('page', 1, type=int)
    q = request.args.get('q', '').strip()
    program_id = request.args.get('program_id', '', type=str)
    status = request.args.get('status', 'active')

    query = Student.query

    if status and status != 'all':
        query = query.filter_by(status=status)
    if q:
        query = query.filter(
            db.or_(
                Student.full_name.ilike(f'%{q}%'),
                Student.roll_number.ilike(f'%{q}%'),
            )
        )
    if program_id:
        query = query.filter_by(program_id=int(program_id))

    students = query.order_by(Student.roll_number).paginate(page=page, per_page=20, error_out=False)
    programs = Program.query.filter_by(active=True).order_by(Program.name).all()

    return render_template('students/index.html', students=students, programs=programs,
                           q=q, program_id=program_id, status=status)


@students_bp.route('/add', methods=['GET', 'POST'])
@login_required
@admin_required
def add():
    form = StudentForm()
    form.program_id.choices = [(p.id, p.name) for p in Program.query.filter_by(active=True).order_by(Program.name).all()]
    form.section_id.choices = [(0, '-- Select Section --')] + [
        (s.id, s.display_name) for s in Section.query.filter_by(active=True).order_by(Section.section_name).all()
    ]

    if form.validate_on_submit():
        existing = Student.query.filter_by(roll_number=form.roll_number.data.strip()).first()
        if existing:
            flash(f'Roll number "{form.roll_number.data}" is already registered.', 'danger')
        else:
            student = Student(
                roll_number=form.roll_number.data.strip().upper(),
                full_name=form.full_name.data.strip(),
                program_id=form.program_id.data,
                section_id=form.section_id.data if form.section_id.data else None,
                email=form.email.data.strip() if form.email.data else None,
                phone=form.phone.data.strip() if form.phone.data else None,
                gender=form.gender.data,
                admission_date=form.admission_date.data,
                status='active',
            )
            db.session.add(student)
            db.session.flush()

            if form.section_id.data:
                enroll = Enrollment(
                    student_id=student.id,
                    section_id=form.section_id.data,
                    start_date=form.admission_date.data,
                    status='active',
                )
                db.session.add(enroll)

            log_action(current_user.id, 'create', 'student', student.id,
                       f'Added student {student.roll_number}')
            db.session.commit()
            flash(f'Student {student.full_name} added successfully.', 'success')
            return redirect(url_for('students.detail', student_id=student.id))

    return render_template('students/form.html', form=form, title='Add Student')


@students_bp.route('/<int:student_id>')
@login_required
def detail(student_id):
    student = Student.query.get_or_404(student_id)
    include_leave = leave_counts_in_denominator()

    subj_rows = (
        db.session.query(
            Subject.code,
            Subject.title,
            func.sum(db.case((AttendanceRecord.status == 'present', 1), else_=0)).label('present_cnt'),
            func.sum(db.case((AttendanceRecord.status == 'absent', 1), else_=0)).label('absent_cnt'),
            func.sum(db.case((AttendanceRecord.status == 'leave', 1), else_=0)).label('leave_cnt'),
        )
        .join(AttendanceSession, AttendanceSession.subject_id == Subject.id)
        .join(AttendanceRecord, AttendanceRecord.session_id == AttendanceSession.id)
        .filter(
            AttendanceRecord.student_id == student.id,
            AttendanceSession.status.in_(['submitted', 'locked']),
        )
        .group_by(Subject.id, Subject.code, Subject.title)
        .order_by(Subject.code)
        .all()
    )

    attendance_summary = []
    tot_p = tot_a = tot_l = 0
    for row in subj_rows:
        stats = calculate_attendance_stats(row.present_cnt, row.absent_cnt, row.leave_cnt, include_leave)
        stats['code'] = row.code
        stats['title'] = row.title
        attendance_summary.append(stats)
        tot_p += stats['present']
        tot_a += stats['absent']
        tot_l += stats['leave']

    overall_attendance = calculate_attendance_stats(tot_p, tot_a, tot_l, include_leave)
    return render_template(
        'students/detail.html',
        student=student,
        attendance_summary=attendance_summary,
        overall_attendance=overall_attendance,
    )


@students_bp.route('/<int:student_id>/edit', methods=['GET', 'POST'])
@login_required
@admin_required
def edit(student_id):
    student = Student.query.get_or_404(student_id)
    form = StudentForm(obj=student)
    form.program_id.choices = [(p.id, p.name) for p in Program.query.filter_by(active=True).order_by(Program.name).all()]
    form.section_id.choices = [(0, '-- Select Section --')] + [
        (s.id, s.display_name) for s in Section.query.filter_by(active=True).order_by(Section.section_name).all()
    ]
    if request.method == 'GET':
        form.section_id.data = student.section_id or 0

    if form.validate_on_submit():
        existing = Student.query.filter(
            Student.roll_number == form.roll_number.data.strip().upper(),
            Student.id != student_id
        ).first()
        if existing:
            flash(f'Roll number "{form.roll_number.data}" is taken by another student.', 'danger')
        else:
            new_section_id = form.section_id.data if form.section_id.data else None
            old_section_id = student.section_id
            student.roll_number = form.roll_number.data.strip().upper()
            student.full_name = form.full_name.data.strip()
            student.program_id = form.program_id.data
            student.section_id = new_section_id
            student.email = form.email.data.strip() if form.email.data else None
            student.phone = form.phone.data.strip() if form.phone.data else None
            student.gender = form.gender.data
            student.admission_date = form.admission_date.data

            if new_section_id != old_section_id:
                Enrollment.query.filter_by(student_id=student.id, status='active').update({
                    'status': 'completed',
                    'end_date': date.today(),
                })
                if new_section_id:
                    existing_enroll = Enrollment.query.filter_by(
                        student_id=student.id,
                        section_id=new_section_id,
                    ).first()
                    if existing_enroll:
                        existing_enroll.status = 'active'
                        existing_enroll.end_date = None
                    else:
                        db.session.add(Enrollment(
                            student_id=student.id,
                            section_id=new_section_id,
                            start_date=date.today(),
                            status='active',
                        ))

            log_action(current_user.id, 'update', 'student', student.id,
                       f'Updated student {student.roll_number}')
            db.session.commit()
            flash('Student record updated.', 'success')
            return redirect(url_for('students.detail', student_id=student.id))

    return render_template('students/form.html', form=form, title='Edit Student', student=student)


@students_bp.route('/import/template')
@login_required
@admin_required
def import_template():
    headers = ['roll_number', 'full_name', 'program_code', 'section_name', 'semester', 'email', 'phone', 'gender', 'admission_date']
    sample = [
        ['24CS101', 'Aarav Kumar', 'BTECH-CSE', 'B', '4', 'aarav@example.com', '9876543210', 'Male', str(date.today())],
        ['24CS102', 'Priya Sharma', 'BTECH-CSE', 'B', '4', 'priya@example.com', '9876543211', 'Female', str(date.today())],
    ]
    buf = generate_csv(headers, sample)
    return send_file(buf, mimetype='text/csv', as_attachment=True, download_name='students_import_template.csv')


@students_bp.route('/import', methods=['GET', 'POST'])
@login_required
@admin_required
def import_csv():
    form = StudentImportForm()
    programs = Program.query.filter_by(active=True).order_by(Program.name).all()
    sections = Section.query.filter_by(active=True).order_by(Section.section_name).all()
    form.default_program_id.choices = [(0, '-- Use CSV program_code --')] + [(p.id, f'{p.code} - {p.name}') for p in programs]
    form.default_section_id.choices = [(0, '-- Use CSV section_name / Optional --')] + [(s.id, s.display_name) for s in sections]

    report = None
    if form.validate_on_submit():
        raw_bytes = form.csv_file.data.read()
        try:
            text = raw_bytes.decode('utf-8-sig')
        except UnicodeDecodeError:
            text = raw_bytes.decode('latin-1', errors='replace')

        reader = csv.DictReader(io.StringIO(text))
        if not reader.fieldnames:
            flash('CSV file is empty or missing column headers.', 'danger')
            return render_template('students/import.html', form=form)

        prog_by_code = {p.code.upper(): p for p in programs}
        sec_lookup = {
            (s.program_id, str(s.semester), s.section_name.upper()): s
            for s in sections
        }
        sec_by_prog_name = {
            (s.program_id, s.section_name.upper()): s
            for s in sections
        }

        imported_count = 0
        skipped = []
        seen_rolls = set()

        for row_num, raw_row in enumerate(reader, start=2):
            row = {(k or '').strip().lower(): (v or '').strip() for k, v in raw_row.items()}
            roll = row.get('roll_number', '').upper()
            name = row.get('full_name', '')
            if not roll or not name:
                skipped.append(f'Row {row_num}: Missing roll_number or full_name.')
                continue
            if roll in seen_rolls or Student.query.filter_by(roll_number=roll).first():
                skipped.append(f'Row {row_num} ({roll}): Duplicate roll number.')
                continue

            prog_code = row.get('program_code', '').upper()
            prog_id = prog_by_code[prog_code].id if prog_code in prog_by_code else (form.default_program_id.data or None)
            if not prog_id:
                skipped.append(f'Row {row_num} ({roll}): Unknown program_code "{prog_code}" and no fallback program selected.')
                continue

            sec_name = row.get('section_name', '').upper()
            sem_val = row.get('semester', '')
            section_id = None
            if sec_name and sem_val and (prog_id, sem_val, sec_name) in sec_lookup:
                section_id = sec_lookup[(prog_id, sem_val, sec_name)].id
            elif sec_name and (prog_id, sec_name) in sec_by_prog_name:
                section_id = sec_by_prog_name[(prog_id, sec_name)].id
            elif form.default_section_id.data:
                section_id = form.default_section_id.data

            adm_str = row.get('admission_date', '')
            try:
                adm_date = date.fromisoformat(adm_str) if adm_str else date.today()
            except ValueError:
                adm_date = date.today()

            gender = row.get('gender', '').title()
            if gender not in ('Male', 'Female', 'Other'):
                gender = ''

            student = Student(
                roll_number=roll,
                full_name=name,
                program_id=prog_id,
                section_id=section_id,
                email=row.get('email') or None,
                phone=row.get('phone') or None,
                gender=gender or None,
                admission_date=adm_date,
                status='active',
            )
            db.session.add(student)
            db.session.flush()
            if section_id:
                db.session.add(Enrollment(
                    student_id=student.id,
                    section_id=section_id,
                    start_date=adm_date,
                    status='active',
                ))
            seen_rolls.add(roll)
            imported_count += 1

        if imported_count:
            log_action(current_user.id, 'bulk_import', 'student', None,
                       f'Imported {imported_count} student(s) via CSV (skipped {len(skipped)})')
            db.session.commit()
            flash(f'Successfully imported {imported_count} student(s).', 'success')
        else:
            db.session.rollback()
            flash('No students were imported. Check the skipped rows below.', 'warning')

        report = {'imported': imported_count, 'skipped': skipped}

    return render_template('students/import.html', form=form, report=report)


@students_bp.route('/<int:student_id>/archive', methods=['POST'])
@login_required
@admin_required
def archive(student_id):
    student = Student.query.get_or_404(student_id)
    student.status = 'archived'
    log_action(current_user.id, 'archive', 'student', student.id,
               f'Archived student {student.roll_number}')
    db.session.commit()
    flash(f'Student {student.full_name} has been archived.', 'warning')
    return redirect(url_for('students.index'))


@students_bp.route('/<int:student_id>/delete', methods=['POST'])
@login_required
@super_admin_required
def delete(student_id):
    student = Student.query.get_or_404(student_id)
    
    # Cascade delete any attendance records
    for r in student.attendance_records.all():
        db.session.delete(r)

    # Remove enrollments
    for e in student.enrollments.all():
        db.session.delete(e)

    roll = student.roll_number
    name = student.full_name
    log_action(current_user.id, 'delete', 'student', student.id,
               f'Deleted student {roll} ({name}) and cascaded attendance records')
    db.session.delete(student)
    db.session.commit()
    flash(f'Student "{name}" ({roll}) has been permanently deleted.', 'success')
    return redirect(url_for('students.index'))
