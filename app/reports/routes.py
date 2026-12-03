from datetime import date
from flask import Blueprint, render_template, request, send_file
from flask_login import login_required, current_user
from sqlalchemy import func
from app.extensions import db
from app.models.student import Student
from app.models.faculty import FacultyAssignment
from app.models.attendance import AttendanceSession, AttendanceRecord
from app.models.academic import Section, Subject, Program
from app.utils.decorators import faculty_or_admin_required
from app.utils.attendance_helpers import calculate_attendance_stats, leave_counts_in_denominator
from app.utils.csv_export import generate_csv

reports_bp = Blueprint('reports', __name__, url_prefix='/reports')


def _parse_date(val, default):
    try:
        return date.fromisoformat(val) if val else default
    except ValueError:
        return default


def _scoped_sections_and_subjects():
    """Return sections and subjects scoped by the logged-in user's role."""
    if current_user.is_faculty() and current_user.faculty_profile:
        fac_id = current_user.faculty_profile.id
        assigned = FacultyAssignment.query.filter_by(faculty_id=fac_id).all()
        sec_ids = list({a.section_id for a in assigned})
        subj_ids = list({a.subject_id for a in assigned})
        sections = Section.query.filter(Section.id.in_(sec_ids)).order_by(Section.section_name).all() if sec_ids else []
        subjects = Subject.query.filter(Subject.id.in_(subj_ids)).order_by(Subject.code).all() if subj_ids else []
        return sections, subjects

    if current_user.is_dept_head() and current_user.faculty_profile:
        dept_id = current_user.faculty_profile.department_id
        sections = Section.query.join(Program).filter(Program.department_id == dept_id, Section.active == True).order_by(Section.section_name).all()
        subjects = Subject.query.join(Program).filter(Program.department_id == dept_id, Subject.active == True).order_by(Subject.code).all()
        return sections, subjects

    sections = Section.query.filter_by(active=True).order_by(Section.section_name).all()
    subjects = Subject.query.filter_by(active=True).order_by(Subject.code).all()
    return sections, subjects


@reports_bp.route('/')
@login_required
@faculty_or_admin_required
def index():
    return render_template('reports/index.html')


@reports_bp.route('/attendance')
@login_required
@faculty_or_admin_required
def attendance_report():
    today = date.today()
    start = _parse_date(request.args.get('start'), date(today.year, today.month, 1))
    end = _parse_date(request.args.get('end'), today)

    if end < start:
        end = start

    section_id = request.args.get('section_id', type=int)
    subject_id = request.args.get('subject_id', type=int)
    shortage_only = request.args.get('shortage_only') == '1'
    threshold = request.args.get('threshold', 75, type=float)
    include_leave = leave_counts_in_denominator()

    query = (
        db.session.query(
            Student.id,
            Student.roll_number,
            Student.full_name,
            func.sum(db.case((AttendanceRecord.status == 'present', 1), else_=0)).label('present_count'),
            func.sum(db.case((AttendanceRecord.status == 'absent', 1), else_=0)).label('absent_count'),
            func.sum(db.case((AttendanceRecord.status == 'leave', 1), else_=0)).label('leave_count'),
        )
        .join(AttendanceRecord, AttendanceRecord.student_id == Student.id)
        .join(AttendanceSession, AttendanceSession.id == AttendanceRecord.session_id)
        .filter(
            AttendanceSession.session_date >= start,
            AttendanceSession.session_date <= end,
            AttendanceSession.status.in_(['submitted', 'locked']),
        )
    )

    if current_user.is_dept_head() and current_user.faculty_profile:
        dept_id = current_user.faculty_profile.department_id
        query = query.join(Section, AttendanceSession.section_id == Section.id).join(Program, Section.program_id == Program.id).filter(Program.department_id == dept_id)
    elif current_user.is_faculty() and current_user.faculty_profile:
        fac_id = current_user.faculty_profile.id
        assigned = FacultyAssignment.query.filter_by(faculty_id=fac_id).all()
        pair_filters = [
            db.and_(AttendanceSession.section_id == a.section_id, AttendanceSession.subject_id == a.subject_id)
            for a in assigned
        ]
        if pair_filters:
            query = query.filter(db.or_(AttendanceSession.faculty_id == fac_id, *pair_filters))
        else:
            query = query.filter(AttendanceSession.faculty_id == fac_id)

    if section_id:
        query = query.filter(AttendanceSession.section_id == section_id)
    if subject_id:
        query = query.filter(AttendanceSession.subject_id == subject_id)

    results = query.group_by(Student.id, Student.roll_number, Student.full_name).all()

    report_rows = []
    for row in results:
        stats = calculate_attendance_stats(row.present_count, row.absent_count, row.leave_count, include_leave)
        if shortage_only and (stats['percentage'] is None or stats['percentage'] >= threshold):
            continue
        report_rows.append({
            'student_id': row.id,
            'roll_number': row.roll_number,
            'full_name': row.full_name,
            'total_sessions': stats['effective_total'],
            'present_count': stats['present'],
            'absent_count': stats['absent'],
            'leave_count': stats['leave'],
            'percentage': stats['percentage'],
        })

    sections, subjects = _scoped_sections_and_subjects()

    export = request.args.get('export')
    if export == 'csv':
        headers = ['Roll Number', 'Student Name', 'Effective Classes', 'Present', 'Absent', 'Leave', 'Attendance %']
        rows = [
            [r['roll_number'], r['full_name'], r['total_sessions'],
             r['present_count'], r['absent_count'], r['leave_count'],
             r['percentage'] if r['percentage'] is not None else 'N/A']
            for r in sorted(report_rows, key=lambda x: x['roll_number'])
        ]
        csv_buf = generate_csv(headers, rows)
        return send_file(csv_buf, mimetype='text/csv',
                         as_attachment=True,
                         download_name=f'attendance_{start}_{end}.csv')

    return render_template(
        'reports/attendance.html',
        report_rows=report_rows,
        start=start, end=end,
        sections=sections, subjects=subjects,
        section_id=section_id, subject_id=subject_id,
        shortage_only=shortage_only, threshold=threshold,
        include_leave=include_leave,
    )


@reports_bp.route('/subject-matrix')
@login_required
@faculty_or_admin_required
def subject_matrix():
    """Subject-wise attendance matrix and <75% detainee/shortage list."""
    today = date.today()
    start = _parse_date(request.args.get('start'), date(today.year, today.month, 1))
    end = _parse_date(request.args.get('end'), today)
    if end < start:
        end = start

    section_id = request.args.get('section_id', type=int)
    shortage_only = request.args.get('shortage_only') == '1'
    threshold = request.args.get('threshold', 75, type=float)
    include_leave = leave_counts_in_denominator()

    sections, scoped_subjects = _scoped_sections_and_subjects()
    if not section_id and sections:
        section_id = sections[0].id

    session_query = AttendanceSession.query.filter(
        AttendanceSession.session_date >= start,
        AttendanceSession.session_date <= end,
        AttendanceSession.status.in_(['submitted', 'locked']),
    )
    if section_id:
        session_query = session_query.filter(AttendanceSession.section_id == section_id)

    records = (
        db.session.query(
            Student.id.label('student_id'),
            Student.roll_number,
            Student.full_name,
            Subject.id.label('subject_id'),
            Subject.code.label('subject_code'),
            Subject.title.label('subject_title'),
            func.sum(db.case((AttendanceRecord.status == 'present', 1), else_=0)).label('present_cnt'),
            func.sum(db.case((AttendanceRecord.status == 'absent', 1), else_=0)).label('absent_cnt'),
            func.sum(db.case((AttendanceRecord.status == 'leave', 1), else_=0)).label('leave_cnt'),
        )
        .join(AttendanceRecord, AttendanceRecord.student_id == Student.id)
        .join(AttendanceSession, AttendanceSession.id == AttendanceRecord.session_id)
        .join(Subject, Subject.id == AttendanceSession.subject_id)
        .filter(
            AttendanceSession.session_date >= start,
            AttendanceSession.session_date <= end,
            AttendanceSession.status.in_(['submitted', 'locked']),
        )
    )
    if section_id:
        records = records.filter(AttendanceSession.section_id == section_id)
    if current_user.is_dept_head() and current_user.faculty_profile:
        dept_id = current_user.faculty_profile.department_id
        records = records.join(Section, AttendanceSession.section_id == Section.id).join(Program, Section.program_id == Program.id).filter(Program.department_id == dept_id)

    raw_rows = records.group_by(
        Student.id, Student.roll_number, Student.full_name, Subject.id, Subject.code, Subject.title
    ).all()

    subject_cols_map = {}
    student_map = {}
    for r in raw_rows:
        subject_cols_map[r.subject_id] = {'id': r.subject_id, 'code': r.subject_code, 'title': r.subject_title}
        st_entry = student_map.setdefault(r.student_id, {
            'student_id': r.student_id,
            'roll_number': r.roll_number,
            'full_name': r.full_name,
            'subjects': {},
            'tot_p': 0,
            'tot_a': 0,
            'tot_l': 0,
        })
        stats = calculate_attendance_stats(r.present_cnt, r.absent_cnt, r.leave_cnt, include_leave)
        st_entry['subjects'][r.subject_id] = stats
        st_entry['tot_p'] += stats['present']
        st_entry['tot_a'] += stats['absent']
        st_entry['tot_l'] += stats['leave']

    subject_cols = sorted(subject_cols_map.values(), key=lambda x: x['code'])
    matrix_rows = []
    for st in sorted(student_map.values(), key=lambda x: x['roll_number']):
        overall = calculate_attendance_stats(st['tot_p'], st['tot_a'], st['tot_l'], include_leave)
        if shortage_only and (overall['percentage'] is None or overall['percentage'] >= threshold):
            continue
        st['overall'] = overall
        matrix_rows.append(st)

    if request.args.get('export') == 'csv':
        headers = ['Roll Number', 'Student Name'] + [f"{s['code']} (%)" for s in subject_cols] + ['Present', 'Effective Total', 'Overall %', 'Eligibility']
        csv_rows = []
        for st in matrix_rows:
            sub_cells = [
                st['subjects'][s['id']]['percentage'] if s['id'] in st['subjects'] and st['subjects'][s['id']]['percentage'] is not None else 'N/A'
                for s in subject_cols
            ]
            pct = st['overall']['percentage']
            elig = 'N/A' if pct is None else ('Eligible' if pct >= threshold else 'Shortage')
            csv_rows.append([
                st['roll_number'], st['full_name'], *sub_cells,
                st['overall']['present'], st['overall']['effective_total'],
                pct if pct is not None else 'N/A', elig,
            ])
        csv_buf = generate_csv(headers, csv_rows)
        return send_file(csv_buf, mimetype='text/csv', as_attachment=True,
                         download_name=f'subject_matrix_{start}_{end}.csv')

    selected_section = Section.query.get(section_id) if section_id else None
    return render_template(
        'reports/subject_matrix.html',
        matrix_rows=matrix_rows,
        subject_cols=subject_cols,
        sections=sections,
        section_id=section_id,
        selected_section=selected_section,
        start=start,
        end=end,
        shortage_only=shortage_only,
        threshold=threshold,
        include_leave=include_leave,
    )


@reports_bp.route('/students')
@login_required
@faculty_or_admin_required
def students_report():
    program_id = request.args.get('program_id', type=int)
    status = request.args.get('status', 'active')

    query = Student.query
    if status != 'all':
        query = query.filter_by(status=status)
    if program_id:
        query = query.filter_by(program_id=program_id)

    students = query.order_by(Student.roll_number).all()
    programs = Program.query.filter_by(active=True).order_by(Program.name).all()

    export = request.args.get('export')
    if export == 'csv':
        headers = ['Roll Number', 'Full Name', 'Program', 'Email', 'Phone', 'Status']
        rows = [
            [s.roll_number, s.full_name,
             s.program.name if s.program else '',
             s.email or '', s.phone or '', s.status]
            for s in students
        ]
        csv_buf = generate_csv(headers, rows)
        return send_file(csv_buf, mimetype='text/csv', as_attachment=True,
                         download_name='students_report.csv')

    return render_template('reports/students.html', students=students,
                           programs=programs, program_id=program_id, status=status)
