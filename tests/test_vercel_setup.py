import json
import os
import subprocess
import sys
from pathlib import Path


def test_vercel_config_valid_json_and_files():
    root = Path(__file__).resolve().parents[1]
    vercel_cfg = json.loads((root / 'vercel.json').read_text(encoding='utf-8'))
    assert vercel_cfg['rewrites'] == [{'source': '/(.*)', 'destination': '/api/index'}]
    assert 'api/index.py' in vercel_cfg['functions']
    assert (root / 'api' / 'index.py').exists()
    assert (root / '.python-version').exists()


def test_vercel_runtime_simulation_and_static_assets(tmp_path):
    """Simulate Vercel serverless environment (no .env, VERCEL=1) in a clean subprocess."""
    root = Path(__file__).resolve().parents[1]
    env = os.environ.copy()
    env['VERCEL'] = '1'
    env['FLASK_ENV'] = 'production'
    env.pop('DATABASE_URL', None)
    env.pop('UPLOAD_FOLDER', None)
    # Force Windows temp dir inside pytest's tmp_path for clean isolation
    env['TMP'] = str(tmp_path)
    env['TEMP'] = str(tmp_path)

    script = "\n".join([
        "from pathlib import Path",
        "from api.index import app",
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
        "assert client.get('/static/uploads/assignments/probe.txt').status_code == 200",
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
