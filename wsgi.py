"""WSGI and Vercel Serverless Entrypoint for LearnHub LMS."""

import os
import sys
import traceback

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

os.environ.setdefault('FLASK_ENV', 'production')

try:
    from app import create_app
    from app.services.db_bootstrap import ensure_external_db_seeded

    app = create_app(os.environ.get('FLASK_ENV', 'production'))
    ensure_external_db_seeded(app)
except Exception:
    traceback.print_exc(file=sys.stderr)
    raise
