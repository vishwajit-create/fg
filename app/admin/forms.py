from flask_wtf import FlaskForm
from wtforms import StringField, SelectField, PasswordField, BooleanField, TextAreaField, IntegerField, SubmitField
from wtforms.validators import DataRequired, Length, Email, EqualTo, Optional, NumberRange


class UserCreateForm(FlaskForm):
    username = StringField('Username *', validators=[DataRequired(), Length(min=3, max=80)])
    email = StringField('Email *', validators=[DataRequired(), Email(), Length(max=120)])
    password = PasswordField('Password *', validators=[DataRequired(), Length(min=8)])
    confirm_password = PasswordField('Confirm Password *',
                                     validators=[DataRequired(), EqualTo('password')])
    role_id = SelectField('Role *', coerce=int, validators=[DataRequired()])
    faculty_id = SelectField('Linked Faculty Profile', coerce=int, validators=[Optional()])
    submit = SubmitField('Create User')


class UserEditForm(FlaskForm):
    email = StringField('Email *', validators=[DataRequired(), Email(), Length(max=120)])
    role_id = SelectField('Role *', coerce=int, validators=[DataRequired()])
    faculty_id = SelectField('Linked Faculty Profile', coerce=int, validators=[Optional()])
    new_password = PasswordField('Reset Password (Optional)', validators=[Optional(), Length(min=6, max=128)])
    must_change_password = BooleanField('Require Password Change on Next Login')
    active = BooleanField('Account Active')
    submit = SubmitField('Save Changes')


class InstitutionSettingsForm(FlaskForm):
    institution_name = StringField('Institution Full Name *', validators=[DataRequired(), Length(max=200)])
    short_name = StringField('Short Name / Acronym', validators=[Optional(), Length(max=50)])
    address = TextAreaField('Address', validators=[Optional()])
    phone = StringField('Phone', validators=[Optional(), Length(max=20)])
    email = StringField('Official Email', validators=[Optional(), Email(), Length(max=120)])
    website = StringField('Website URL', validators=[Optional(), Length(max=200)])
    academic_year_id = SelectField('Active Academic Year', coerce=int, validators=[Optional()])
    attendance_edit_window_hours = IntegerField(
        'Attendance Edit Window (Hours)',
        default=24,
        validators=[NumberRange(min=1, max=720)],
    )
    leave_counts_in_denominator = BooleanField('Count Approved Leave in Attendance Denominator')
    submit = SubmitField('Save Institution Settings')
