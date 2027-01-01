import os
import subprocess
import sys
import tomllib
from pathlib import Path

TEST_PROD_SECRET = 'test-production-secret-key-at-least-32-chars-long-0123456789'


def test_vercel_config_valid_toml_and_files():
    root = Path(__file__).resolve().parents[1]
    pyproject = tomllib.loads((root / 'pyproject.toml').read_text(encoding='utf-8'))
    assert pyproject['tool']['vercel']['entrypoint'] == 'wsgi:app'
    assert pyproject['tool']['uv']['package'] is False
    deps = pyproject['project']['dependencies']
    assert any(d.startswith('Flask>=') for d in deps)
    assert any(d.startswith('Flask-SQLAlchemy>=') for d in deps)
    assert any(d.startswith('PyMuPDF>=') for d in deps)
    assert any(d.startswith('psycopg[binary]>=') for d in deps)
    assert (root / 'wsgi.py').exists()
    assert (root / '.python-version').exists()
    assert not (root / 'vercel.json').exists()


def test_production_requires_strong_secret_key():
    """Production startup must fail fast when SECRET_KEY is missing or weak."""
    root = Path(__file__).resolve().parents[1]
    for bad_secret in ('', 'default-dev-secret-key-replace-me', 'too-short'):
        env = os.environ.copy()
        env['FLASK_ENV'] = 'production'
        if bad_secret:
            env['SECRET_KEY'] = bad_secret
        else:
            env.pop('SECRET_KEY', None)

        proc = subprocess.run(
            [sys.executable, '-c', "from app import create_app; create_app('production')"],
            cwd=str(root),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode != 0, f"Expected failure for SECRET_KEY={bad_secret!r}"
        assert 'SECRET_KEY' in proc.stderr


def test_vercel_runtime_simulation_and_static_assets(tmp_path):
    """Simulate Vercel serverless environment (VERCEL=1) in a clean subprocess."""
    root = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env['VERCEL'] = '1'
    env['FLASK_ENV'] = 'production'
    env['SECRET_KEY'] = TEST_PROD_SECRET
    env.pop('DATABASE_URL', None)
    env.pop('UPLOAD_FOLDER', None)
    # Force Windows temp dir inside pytest's tmp_path for clean isolation
    env['TMP'] = str(tmp_path)
    env['TEMP'] = str(tmp_path)

    script = "\n".join([
        "from pathlib import Path",
        "from wsgi import app",
        "assert 'learnhub_vercel_tmp' in app.config['SQLALCHEMY_DATABASE_URI'] or '/tmp/' in app.config['SQLALCHEMY_DATABASE_URI'], app.config['SQLALCHEMY_DATABASE_URI']",
        "assert 'uploads' in app.config['UPLOAD_FOLDER']",
        "sample = Path(app.config['UPLOAD_FOLDER']) / 'assignments' / 'probe.txt'",
        "sample.parent.mkdir(parents=True, exist_ok=True)",
        "sample.write_text('ok', encoding='utf-8')",
        "client = app.test_client()",
        "assert client.get('/', headers={'X-Forwarded-Proto': 'https'}).status_code == 200",
        "assert client.get('/roadmaps/ai-engineer-roadmap').status_code == 200",
        "assert client.get('/static/css/custom.css').status_code == 200",
        "assert client.get('/static/js/main.js').status_code == 200",
        "assert client.get('/static/js/pyodide_worker.js').status_code == 200",
        "assert client.get('/static/js/code_lab_runner.js').status_code == 200",
        "res_up = client.get('/static/uploads/assignments/probe.txt', follow_redirects=False)",
        "assert res_up.status_code == 302 and '/auth/login' in res_up.headers['Location'], res_up.status_code",
        "print('VERCEL_SIM_OK')",
    ])
    proc = subprocess.run(
        [sys.executable, '-c', script],
        cwd=str(root),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"STDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    assert 'VERCEL_SIM_OK' in proc.stdout


def test_db_bootstrap_copies_all_seeded_tables(tmp_path):
    """Verify SQLite -> empty DB bootstrap copies schema and data faithfully."""
    root = Path(__file__).resolve().parents[1]
    target_db = tmp_path / 'cloud_target.db'
    env = os.environ.copy()
    env['DATABASE_URL'] = f"sqlite:///{target_db}"
    env['FLASK_ENV'] = 'production'
    env['SECRET_KEY'] = TEST_PROD_SECRET

    script_direct = "\n".join([
        "from pathlib import Path",
        "from app import create_app",
        "from app.services.db_bootstrap import seed_external_db_from_sqlite",
        "from app.models.catalog import Roadmap, Course",
        "from app.models.users import User",
        "app = create_app('production')",
        f"src = Path(r'{root / 'instance' / 'lms.db'}')",
        "with app.app_context():",
        "    assert seed_external_db_from_sqlite(src) is True",
        "    assert seed_external_db_from_sqlite(src) is False",
        "    assert Roadmap.query.count() == 6",
        "    assert Course.query.count() == 21",
        "    assert User.query.count() == 10",
        "print('BOOTSTRAP_OK')",
    ])
    proc = subprocess.run(
        [sys.executable, '-c', script_direct],
        cwd=str(root),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"STDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    assert 'BOOTSTRAP_OK' in proc.stdout
