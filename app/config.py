import os
from dotenv import load_dotenv

load_dotenv()

basedir = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))


class Config:
    SECRET_KEY = os.environ.get('SECRET_KEY') or 'dev-secret-key-change-in-production'
    db_url = os.environ.get('DATABASE_URL')
    if db_url:
        if db_url.startswith('postgres://'):
            db_url = db_url.replace('postgres://', 'postgresql+psycopg2://', 1)
        elif db_url.startswith('postgresql://'):
            db_url = db_url.replace('postgresql://', 'postgresql+psycopg2://', 1)

        # Automatic IPv4 Pooler conversion for Supabase on IPv6-restricted hosts (like Render)
        supabase_poolers = {
            'db.bqlwldhatuphlruwlaug.supabase.co': (
                'bqlwldhatuphlruwlaug',
                'aws-1-ap-northeast-1.pooler.supabase.com',
            ),
            'db.ckgilqoqprkeutxvzmth.supabase.co': (
                'ckgilqoqprkeutxvzmth',
                'aws-1-ap-northeast-1.pooler.supabase.com',
            ),
        }
        for direct_host, (project_ref, pooler_host) in supabase_poolers.items():
            if direct_host in db_url:
                db_url = db_url.replace(f'@{direct_host}', f'@{pooler_host}')
                if '://postgres:' in db_url:
                    db_url = db_url.replace('://postgres:', f'://postgres.{project_ref}:')
                break

    SQLALCHEMY_DATABASE_URI = db_url or \
        'sqlite:///' + os.path.join(basedir, 'instance', 'csfms.db').replace('\\', '/')

    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {
        'pool_pre_ping': True,
        'pool_recycle': 280,
    }
    WTF_CSRF_ENABLED = True
    INSTITUTION_NAME = os.environ.get('INSTITUTION_NAME', 'College Student & Faculty Management System')
    TIMEZONE = os.environ.get('TIMEZONE', 'Asia/Kolkata')
    ROWS_PER_PAGE = 20
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'

    # Email / SMTP settings for OTP password reset
    MAIL_SERVER = os.environ.get('MAIL_SERVER', '')
    MAIL_PORT = int(os.environ.get('MAIL_PORT', '587'))
    MAIL_USE_TLS = os.environ.get('MAIL_USE_TLS', 'true').lower() in ('true', '1', 'yes')
    MAIL_USERNAME = os.environ.get('MAIL_USERNAME', '')
    MAIL_PASSWORD = os.environ.get('MAIL_PASSWORD', '')
    MAIL_DEFAULT_SENDER = os.environ.get('MAIL_DEFAULT_SENDER') or os.environ.get('MAIL_USERNAME', '')


class DevelopmentConfig(Config):
    DEBUG = True


class ProductionConfig(Config):
    DEBUG = False
    WTF_CSRF_SSL_STRICT = True
    SESSION_COOKIE_SECURE = True



config = {
    'development': DevelopmentConfig,
    'production': ProductionConfig,
    'default': DevelopmentConfig,
}
