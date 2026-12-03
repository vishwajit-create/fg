from app.models.audit import InstitutionSettings


def leave_counts_in_denominator():
    """Return whether approved leave should count in attendance percentage denominator."""
    try:
        settings = InstitutionSettings.query.first()
        return bool(settings and settings.leave_counts_in_denominator)
    except Exception:
        return False


def calculate_attendance_stats(present_count, absent_count, leave_count, include_leave=None):
    """Compute effective denominator and percentage rounded to 2 decimals."""
    if include_leave is None:
        include_leave = leave_counts_in_denominator()
    present = int(present_count or 0)
    absent = int(absent_count or 0)
    leave = int(leave_count or 0)
    denominator = present + absent + (leave if include_leave else 0)
    pct = round((present / denominator) * 100, 2) if denominator > 0 else None
    return {
        'present': present,
        'absent': absent,
        'leave': leave,
        'total_marked': present + absent + leave,
        'effective_total': denominator,
        'percentage': pct,
    }
