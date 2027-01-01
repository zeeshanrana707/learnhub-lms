"""UI polish regression tests verifying clean design tokens, legal pages, icons, and copy."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_terms_and_privacy_pages_and_footer_links(client):
    res_home = client.get('/')
    assert res_home.status_code == 200
    assert b'/terms' in res_home.data
    assert b'/privacy' in res_home.data

    res_terms = client.get('/terms')
    assert res_terms.status_code == 200
    assert b'Terms of Service' in res_terms.data
    assert b'simulated sandbox mode' in res_terms.data

    res_privacy = client.get('/privacy')
    assert res_privacy.status_code == 200
    assert b'Privacy Policy' in res_privacy.data
    assert b'Pyodide' in res_privacy.data


def test_home_hero_clean_and_shows_product_preview(client):
    res = client.get('/')
    assert res.status_code == 200
    assert b'bi-stars' not in res.data
    assert b'Extend the Possibilities' not in res.data
    assert b'hero-preview-card' in res.data
    assert b'Master Software' in res.data


def test_course_overview_unified_on_bootstrap_icons():
    html = (ROOT / 'app' / 'templates' / 'learning' / 'course_overview.html').read_text(encoding='utf-8')
    assert 'material-symbols-outlined' not in html
    assert 'Material+Symbols+Outlined' not in html
    assert 'bootstrap-icons' in html
    assert 'function setBiIcon(' in html


def test_no_celebratory_emojis_in_cleaned_files():
    emoji_re = re.compile(r'[🚀🎉🏆🎓✨🔥]')
    targets = [
        ROOT / 'app' / 'blueprints' / 'commerce' / 'routes.py',
        ROOT / 'app' / 'blueprints' / 'learning' / 'routes.py',
        ROOT / 'app' / 'services' / 'certificates.py',
        ROOT / 'app' / 'services' / 'orders.py',
        ROOT / 'app' / 'templates' / 'assessments' / 'quiz_result.html',
        ROOT / 'app' / 'templates' / 'catalog' / 'home.html',
        ROOT / 'app' / 'templates' / 'catalog' / 'instructor_dashboard.html',
        ROOT / 'app' / 'templates' / 'catalog' / 'roadmap_detail.html',
        ROOT / 'app' / 'templates' / 'learning' / 'course_overview.html',
    ]
    for path in targets:
        text = path.read_text(encoding='utf-8')
        assert not emoji_re.search(text), f"Unexpected UI emoji found in {path}"


def test_custom_css_has_skeleton_and_no_shimmer_sweep(client):
    res = client.get('/static/css/custom.css')
    assert res.status_code == 200
    css = res.data.decode('utf-8')
    assert '.skeleton' in css
    assert 'prefers-reduced-motion' in css
    assert '.btn-shimmer::after' not in css


def test_roadmaps_page_loads_cleanly(client):
    res = client.get('/roadmaps')
    assert res.status_code == 200
    assert b'Step-by-Step Roadmaps' in res.data
    assert b'#7c3aed' not in res.data
    assert b'#1e1b4b' not in res.data
