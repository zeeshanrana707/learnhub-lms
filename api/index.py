"""Vercel Serverless WSGI Entrypoint for LearnHub LMS."""

import os
import sys

ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

os.environ.setdefault('FLASK_ENV', 'production')

from app import create_app
from app.services.db_bootstrap import ensure_external_db_seeded

app = create_app(os.environ.get('FLASK_ENV', 'production'))
ensure_external_db_seeded(app)
