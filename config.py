import os
import shutil
import tempfile
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / '.env')

DEFAULT_DEV_SECRET_KEY = 'default-dev-secret-key-replace-me'
WEAK_SECRET_KEYS = {
    '',
    DEFAULT_DEV_SECRET_KEY,
    'super-secret-lms-key-change-in-production',
    'change-me',
    'secret',
}


def is_vercel_env() -> bool:
    return bool(os.environ.get('VERCEL') or os.environ.get('VERCEL_ENV'))


def _serverless_tmp_dir() -> Path:
    return Path('/tmp') if os.name != 'nt' else Path(tempfile.gettempdir()) / 'learnhub_vercel_tmp'


def _ensure_vercel_sqlite_copy(source_db: Path, target_db: Path) -> None:
    """Copy bundled read-only SQLite DB to writable /tmp once per serverless container."""
    if target_db.exists() or not source_db.exists():
        return
    target_db.parent.mkdir(parents=True, exist_ok=True)
    tmp_stage = target_db.with_name(f"{target_db.name}.{os.getpid()}.tmp")
    shutil.copyfile(source_db, tmp_stage)
    try:
        os.chmod(tmp_stage, 0o644)
    except OSError:
        pass
    os.replace(tmp_stage, target_db)


def _normalize_postgres_uri(uri: str) -> str:
    """Normalize PostgreSQL scheme for SQLAlchemy 2.0 and prefer installed driver."""
    if uri.startswith('postgres://'):
        uri = 'postgresql://' + uri[len('postgres://'):]
    if uri.startswith('postgresql://'):
        try:
            import psycopg2  # noqa: F401
        except ImportError:
            try:
                import psycopg  # noqa: F401
                uri = 'postgresql+psycopg://' + uri[len('postgresql://'):]
            except ImportError:
                pass
    return uri


def _resolve_database_uri() -> str:
    env_uri = os.environ.get('DATABASE_URL', '').strip()
    instance_db = BASE_DIR / 'instance' / 'lms.db'
    on_vercel = is_vercel_env()

    if env_uri:
        normalized = _normalize_postgres_uri(env_uri)
        if not (on_vercel and normalized.startswith('sqlite') and not normalized.startswith(f"sqlite:///{_serverless_tmp_dir()}")):
            return normalized

    if on_vercel:
        tmp_db = _serverless_tmp_dir() / 'lms.db'
        _ensure_vercel_sqlite_copy(instance_db, tmp_db)
        return f"sqlite:///{tmp_db}"

    if instance_db.exists():
        return f"sqlite:///{instance_db}"
    return f"sqlite:///{BASE_DIR / 'lms.db'}"


def _resolve_upload_folder() -> str:
    default_tmp_uploads = str(_serverless_tmp_dir() / 'uploads')
    raw_upload = os.environ.get('UPLOAD_FOLDER', '').strip()
    on_vercel = is_vercel_env()
    if raw_upload:
        upload_path = Path(raw_upload)
        if not upload_path.is_absolute():
            upload_path = BASE_DIR / upload_path
        # Avoid read-only deployment paths on Vercel when UPLOAD_FOLDER is unconfigured/relative
        if on_vercel and not str(upload_path).startswith(str(_serverless_tmp_dir())):
            return default_tmp_uploads
        return str(upload_path)
    if on_vercel:
        return default_tmp_uploads
    return str(BASE_DIR / 'app' / 'static' / 'uploads')


def resolve_runtime_config(config_name: str) -> dict:
    """Resolve environment-dependent configuration dynamically at app creation time."""
    db_uri = _resolve_database_uri()
    engine_options = {} if db_uri.startswith('sqlite') else {'pool_pre_ping': True, 'pool_recycle': 300}
    env_secret = os.environ.get('SECRET_KEY', '').strip()

    runtime = {
        'SQLALCHEMY_DATABASE_URI': db_uri,
        'SQLALCHEMY_ENGINE_OPTIONS': engine_options,
        'UPLOAD_FOLDER': _resolve_upload_folder(),
        'RESEND_API_KEY': os.environ.get('RESEND_API_KEY', '').strip(),
        'MAIL_FROM': os.environ.get('MAIL_FROM', 'LearnHub <onboarding@resend.dev>').strip(),
        'SMTP_HOST': os.environ.get('SMTP_HOST', '').strip(),
        'SMTP_PORT': int(os.environ.get('SMTP_PORT', '587') or '587'),
        'SMTP_USER': os.environ.get('SMTP_USER', '').strip(),
        'SMTP_PASSWORD': os.environ.get('SMTP_PASSWORD', ''),
        'SMTP_USE_TLS': os.environ.get('SMTP_USE_TLS', 'true').strip().lower() not in ('0', 'false', 'no'),
    }

    if config_name == 'production':
        runtime['SECRET_KEY'] = env_secret
    else:
        runtime['SECRET_KEY'] = env_secret or DEFAULT_DEV_SECRET_KEY

    return runtime


def validate_production_config(app_config) -> None:
    """Fail fast in production if SECRET_KEY is missing, weak, or too short."""
    if app_config.get('TESTING'):
        return
    secret_key = (app_config.get('SECRET_KEY') or '').strip()
    if secret_key in WEAK_SECRET_KEYS or len(secret_key) < 32:
        raise RuntimeError(
            "Production startup aborted: set a strong SECRET_KEY environment variable (>= 32 characters)."
        )


class Config:
    SECRET_KEY = DEFAULT_DEV_SECRET_KEY
    SQLALCHEMY_DATABASE_URI = f"sqlite:///{BASE_DIR / 'lms.db'}"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {}
    TEMPLATES_AUTO_RELOAD = True
    WTF_CSRF_ENABLED = True
    WTF_CSRF_TIME_LIMIT = None
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = 'Lax'
    REMEMBER_COOKIE_DURATION = 86400 * 30  # 30 days
    UPLOAD_FOLDER = str(BASE_DIR / 'app' / 'static' / 'uploads')
    MAX_CONTENT_LENGTH = 16 * 1024 * 1024  # 16 MB max upload
    ALLOWED_EXTENSIONS = {'txt', 'pdf', 'png', 'jpg', 'jpeg', 'zip', 'doc', 'docx', 'py'}
    # Optional Email Delivery (Password Reset)
    RESEND_API_KEY = ''
    MAIL_FROM = 'LearnHub <onboarding@resend.dev>'
    SMTP_HOST = ''
    SMTP_PORT = 587
    SMTP_USER = ''
    SMTP_PASSWORD = ''
    SMTP_USE_TLS = True


class DevelopmentConfig(Config):
    DEBUG = True


class TestingConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = 'sqlite:///:memory:'
    SQLALCHEMY_ENGINE_OPTIONS = {}
    WTF_CSRF_ENABLED = False
    SECRET_KEY = 'testing-secret-key-not-for-production-use-0123456789'
    DEBUG = True


class ProductionConfig(Config):
    SECRET_KEY = ''
    DEBUG = False
    TEMPLATES_AUTO_RELOAD = False
    SESSION_COOKIE_SECURE = True
    REMEMBER_COOKIE_SECURE = True


config_by_name = {
    'development': DevelopmentConfig,
    'testing': TestingConfig,
    'production': ProductionConfig,
    'default': DevelopmentConfig
}
