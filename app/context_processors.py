from flask import current_app
from app.models.audit import InstitutionSettings


def register_context_processors(app):
    @app.context_processor
    def inject_globals():
        settings = None
        try:
            settings = InstitutionSettings.query.first()
        except Exception:
            settings = None

        inst_name = (
            settings.institution_name
            if settings and settings.institution_name
            else current_app.config.get('INSTITUTION_NAME', 'College')
        )
        return {
            'institution_name': inst_name,
            'institution_settings': settings,
        }
