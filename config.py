import os
import shutil
import tempfile
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / '.env')

IS_VERCEL = bool(os.environ.get('VERCEL') or os.environ.get('VERCEL_ENV'))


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

    if env_uri:
        normalized = _normalize_postgres_uri(env_uri)
        if not (IS_VERCEL and normalized.startswith('sqlite') and not normalized.startswith(f"sqlite:///{_serverless_tmp_dir()}")):
            return normalized

    if IS_VERCEL:
        tmp_db = _serverless_tmp_dir() / 'lms.db'
        _ensure_vercel_sqlite_copy(instance_db, tmp_db)
        return f"sqlite:///{tmp_db}"

    if instance_db.exists():
        return f"sqlite:///{instance_db}"
    return f"sqlite:///{BASE_DIR / 'lms.db'}"


def _resolve_upload_folder() -> str:
    default_tmp_uploads = str(_serverless_tmp_dir() / 'uploads')
    raw_upload = os.environ.get('UPLOAD_FOLDER', '').strip()
    if raw_upload:
        upload_path = Path(raw_upload)
        if not upload_path.is_absolute():
            upload_path = BASE_DIR / upload_path
        # Avoid read-only deployment paths on Vercel when UPLOAD_FOLDER is unconfigured/relative
        if IS_VERCEL and not str(upload_path).startswith(str(_serverless_tmp_dir())):
            return default_tmp_uploads
        return str(upload_path)
    if IS_VERCEL:
        return default_tmp_uploads
    return str(BASE_DIR / 'app' / 'static' / 'uploads')


_DB_URI = _resolve_database_uri()


class Config:
    SECRET_KEY = os.environ.get('SECRET_KEY', 'default-dev-secret-key-replace-me')
    SQLALCHEMY_DATABASE_URI = _DB_URI
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = (
        {} if _DB_URI.startswith('sqlite') else {'pool_pre_ping': True, 'pool_recycle': 300}
    )
    TEMPLATES_AUTO_RELOAD = True
    WTF_CSRF_ENABLED = True
    WTF_CSRF_TIME_LIMIT = None
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_DURATION = 86400 * 30  # 30 days
    UPLOAD_FOLDER = _resolve_upload_folder()
    MAX_CONTENT_LENGTH = 16 * 1024 * 1024  # 16 MB max upload
    ALLOWED_EXTENSIONS = {'txt', 'pdf', 'png', 'jpg', 'jpeg', 'zip', 'doc', 'docx', 'py'}


class DevelopmentConfig(Config):
    DEBUG = True


class TestingConfig(Config):
    TESTING = True
    SQLALCHEMY_DATABASE_URI = 'sqlite:///:memory:'
    SQLALCHEMY_ENGINE_OPTIONS = {}
    WTF_CSRF_ENABLED = False
    DEBUG = True


class ProductionConfig(Config):
    DEBUG = False
    TEMPLATES_AUTO_RELOAD = False
    SESSION_COOKIE_SECURE = IS_VERCEL
    REMEMBER_COOKIE_SECURE = IS_VERCEL


config_by_name = {
    'development': DevelopmentConfig,
    'testing': TestingConfig,
    'production': ProductionConfig,
    'default': DevelopmentConfig
}
