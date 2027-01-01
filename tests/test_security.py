"""Security regression tests for LearnHub LMS critical hardening fixes."""

import io
import os
import re
from datetime import datetime, timezone, timedelta

import pytest

from app import create_app
from app.extensions import db
from app.models.users import Role, Permission, RolePermission, User, UserProfile
from app.models.catalog import Department, Category, Course, CoursePrerequisite
from app.models.content import Module, Lesson, Enrollment
from app.models.assessments import (
    Quiz,
    Question,
    QuestionOption,
    Rubric,
    RubricCriterion,
    Assignment,
    Submission,
)


def _extract_csrf_token(html: bytes) -> str:
    match = re.search(rb'name="csrf_token"[^>]*value="([^"]+)"', html)
    if match:
        return match.group(1).decode('utf-8')
    match = re.search(rb'name="csrf-token"[^>]*content="([^"]+)"', html)
    assert match, "CSRF token not found in HTML response"
    return match.group(1).decode('utf-8')


def _create_second_instructor_and_student(app):
    with app.app_context():
        role_inst = Role.query.filter_by(name='instructor').first()
        role_stu = Role.query.filter_by(name='student').first()

        inst2 = User(username='inst_two', email='inst2@test.local', role_id=role_inst.id)
        inst2.set_password('InstTwoPass123!')
        stu2 = User(username='stu_two', email='stu2@test.local', role_id=role_stu.id)
        stu2.set_password('StuTwoPass123!')
        db.session.add_all([inst2, stu2])
        db.session.flush()
        db.session.add(UserProfile(user_id=inst2.id, full_name='Instructor Two'))
        db.session.add(UserProfile(user_id=stu2.id, full_name='Student Two'))
        db.session.commit()
        return inst2.id, stu2.id


# --- 1. PASSWORD RESET, LOGIN & LOGOUT HARDENING ---


def test_password_reset_sends_out_of_band_and_single_use(client, app):
    with app.app_context():
        role_stu = Role.query.filter_by(name='student').first()
        u = User(username='reset_user', email='reset_user@example.com', role_id=role_stu.id)
        u.set_password('OldPassword123!')
        db.session.add(u)
        db.session.commit()

    # Request reset for existing account -> must NOT redirect to token URL
    res = client.post(
        '/auth/reset-password',
        data={'email': 'reset_user@example.com'},
        follow_redirects=False,
    )
    assert res.status_code == 302
    assert '/auth/login' in res.headers['Location']
    assert '/auth/reset-password/' not in res.headers['Location']

    outbox = app.extensions.get('outbox', [])
    assert len(outbox) == 1
    assert outbox[0]['to'] == 'reset_user@example.com'
    reset_url = outbox[0]['reset_url']
    token_path = reset_url.split('/auth/reset-password/', 1)[1]

    # Unknown email returns identical redirect & does not send mail
    res_unknown = client.post(
        '/auth/reset-password',
        data={'email': 'nobody@example.com'},
        follow_redirects=False,
    )
    assert res_unknown.status_code == 302
    assert '/auth/login' in res_unknown.headers['Location']
    assert len(app.extensions.get('outbox', [])) == 1

    # Valid token resets password once
    res_reset = client.post(
        f'/auth/reset-password/{token_path}',
        data={'new_password': 'NewPassword123!', 'confirm_password': 'NewPassword123!'},
        follow_redirects=False,
    )
    assert res_reset.status_code == 302
    assert '/auth/login' in res_reset.headers['Location']

    # Replaying the exact same token after password change must fail
    res_replay = client.get(f'/auth/reset-password/{token_path}', follow_redirects=False)
    assert res_replay.status_code == 302
    assert '/auth/reset-password' in res_replay.headers['Location']

    with app.app_context():
        user = User.query.filter_by(email='reset_user@example.com').first()
        assert user.check_password('NewPassword123!') is True


def test_password_reset_fails_closed_in_production_without_mail(app, client):
    app.config['TESTING'] = False
    app.config['DEBUG'] = False
    app.config['RESEND_API_KEY'] = ''
    app.config['SMTP_HOST'] = ''
    app.config['WTF_CSRF_ENABLED'] = False
    try:
        res = client.post(
            '/auth/reset-password',
            data={'email': 'student@example.com'},
            follow_redirects=True,
        )
        assert res.status_code == 200
        assert b'currently unavailable' in res.data
        assert not app.extensions.get('outbox')
    finally:
        app.config['TESTING'] = True
        app.config['DEBUG'] = True


def test_login_no_enumeration_and_safe_next_redirect(client):
    res_missing = client.post(
        '/auth/login',
        data={'login_id': 'no_such_user', 'password': 'WrongPassword1!'},
        follow_redirects=True,
    )
    res_wrong = client.post(
        '/auth/login',
        data={'login_id': 'student_test', 'password': 'WrongPassword1!'},
        follow_redirects=True,
    )
    assert b'Invalid username/email or password' in res_missing.data
    assert b'Invalid username/email or password' in res_wrong.data
    assert b'student@test.local' not in res_wrong.data
    assert b'No account found' not in res_missing.data

    # Protocol-relative and external next URLs must be ignored
    for evil_next in ('//evil.example/phish', 'https://evil.example/phish', '/\\evil.example'):
        res_login = client.post(
            f'/auth/login?next={evil_next}',
            data={'login_id': 'student_test', 'password': 'StudentPass123!'},
            follow_redirects=False,
        )
        assert res_login.status_code == 302
        assert 'evil.example' not in res_login.headers['Location']
        client.post('/auth/logout')


def test_logout_requires_post(client, auth):
    auth.login('student_test', 'StudentPass123!')
    res_get = client.get('/auth/logout', follow_redirects=False)
    assert res_get.status_code == 405
    res_post = client.post('/auth/logout', follow_redirects=False)
    assert res_post.status_code == 302


# --- 2. PAYWALL, PREREQUISITES & AUTO-ENROLLMENT ---


def test_registration_and_bulk_enroll_skip_paid_and_prereq_courses(client, app, auth):
    with app.app_context():
        inst = User.query.filter_by(username='inst_test').first()
        base_course = Course.query.filter_by(slug='test-course-101').first()
        paid_course = Course(
            title='Paid Course',
            slug='paid-course',
            description='Premium paid course description over twenty chars.',
            price=49.99,
            level='Intermediate',
            status='published',
            created_by=inst.id,
        )
        gated_course = Course(
            title='Gated Free Course',
            slug='gated-free-course',
            description='Free course requiring prerequisite completion.',
            price=0.0,
            level='Advanced',
            status='published',
            created_by=inst.id,
        )
        db.session.add_all([paid_course, gated_course])
        db.session.flush()
        db.session.add(CoursePrerequisite(course_id=gated_course.id, prerequisite_id=base_course.id))
        db.session.commit()
        base_id, paid_id, gated_id = base_course.id, paid_course.id, gated_course.id

    client.post('/auth/register', data={
        'username': 'newstudent',
        'email': 'newstudent@example.com',
        'role': 'student',
        'password': 'Password123!',
        'confirm_password': 'Password123!',
    })
    with app.app_context():
        u = User.query.filter_by(username='newstudent').first()
        enrolled_ids = {e.course_id for e in Enrollment.query.filter_by(user_id=u.id).all()}
        assert base_id in enrolled_ids
        assert paid_id not in enrolled_ids
        assert gated_id not in enrolled_ids

    # Unenrolled student cannot complete paid course or bulk-enroll into paid/gated courses
    auth.login('student_test', 'StudentPass123!')
    res_complete = client.post(
        f'/learn/course/{paid_id}/complete',
        headers={'Accept': 'application/json'},
    )
    assert res_complete.status_code == 403

    client.post('/learn/enroll-all-featured', follow_redirects=False)
    with app.app_context():
        stu = User.query.filter_by(username='student_test').first()
        enrolled_ids = {e.course_id for e in Enrollment.query.filter_by(user_id=stu.id).all()}
        assert base_id in enrolled_ids
        assert paid_id not in enrolled_ids
        assert gated_id not in enrolled_ids


# --- 3. SERVER-SIDE SANDBOX DISABLED & CHALLENGE COMPLETION ---


def test_server_code_execution_disabled_and_challenge_complete_gated(client, auth, app):
    with app.app_context():
        lesson = Lesson.query.first()
        course_id = lesson.module.course_id
        lesson_id = lesson.id

    auth.login('student_test', 'StudentPass123!')

    # Unenrolled -> 403 on both evaluate_code and challenges/complete
    assert client.post('/learn/api/evaluate_code', json={
        'lesson_id': lesson_id, 'difficulty': 'basic', 'code': 'print(1)'
    }).status_code == 403
    assert client.post('/learn/api/challenges/complete', json={
        'lesson_id': lesson_id, 'difficulty': 'basic'
    }).status_code == 403

    # Also unenrolled -> blocked from notes, starter code, and quiz API
    assert client.get(f'/learn/api/programming_quiz/{lesson_id}').status_code == 403
    assert client.get(f'/learn/lesson/{lesson_id}/download-notes', follow_redirects=False).status_code == 302
    assert client.get(f'/learn/lesson/{lesson_id}/download-starter-code', follow_redirects=False).status_code == 302

    # Enroll -> evaluate_code refuses server execution with 410; challenges/complete records progress
    client.post(f'/learn/enroll/{course_id}')
    res_eval = client.post('/learn/api/evaluate_code', json={
        'lesson_id': lesson_id,
        'difficulty': 'basic',
        'code': "import os; os.system('echo PWNED')",
    })
    assert res_eval.status_code == 410
    assert res_eval.get_json()['passed'] is False

    res_done = client.post('/learn/api/challenges/complete', json={
        'lesson_id': lesson_id,
        'difficulty': 'basic',
    })
    assert res_done.status_code == 200
    assert res_done.get_json()['auto_completed'] is True
    assert res_done.get_json()['progress_pct'] > 0

    assert client.get(f'/learn/api/programming_quiz/{lesson_id}').status_code == 200
    assert client.get(f'/learn/lesson/{lesson_id}/download-starter-code').status_code == 200


# --- 4. CROSS-INSTRUCTOR IDOR & RBAC PERMISSIONS ---


def test_cross_instructor_idor_blocked(client, auth, app):
    inst2_id, _ = _create_second_instructor_and_student(app)
    with app.app_context():
        inst1 = User.query.filter_by(username='inst_test').first()
        lesson = Lesson.query.first()
        question = Question.query.first()
        option = QuestionOption.query.first()
        rubric = Rubric(title='Inst1 Rubric', created_by=inst1.id)
        db.session.add(rubric)
        db.session.flush()
        crit = RubricCriterion(rubric_id=rubric.id, description='Clarity', max_points=10.0)
        db.session.add(crit)
        db.session.commit()
        ids = {
            'lesson': lesson.id,
            'question': question.id,
            'option': option.id,
            'rubric': rubric.id,
            'crit': crit.id,
        }

    # Log in as second instructor (does NOT own inst_test's course/rubric)
    auth.login('inst_two', 'InstTwoPass123!')

    assert client.get(f"/learn/lesson/{ids['lesson']}/challenges").status_code == 403
    assert client.post(f"/learn/lesson/{ids['lesson']}/challenges/reset").status_code == 403
    assert client.post(f"/learn/api/lesson/{ids['lesson']}/generate-challenges-template").status_code == 403
    assert client.post(f"/learn/api/sync_lesson_duration/{ids['lesson']}", json={'duration_min': 99}).status_code == 403
    assert client.post(f"/assess/question/{ids['question']}/delete").status_code == 403
    assert client.post(f"/assess/option/{ids['option']}/delete").status_code == 403
    assert client.get(f"/assess/rubric/{ids['rubric']}/edit").status_code == 403
    assert client.post(f"/assess/rubric/{ids['rubric']}/criterion/new", data={'description': 'X', 'max_points': 5}).status_code == 403
    assert client.post(f"/assess/criterion/{ids['crit']}/delete").status_code == 403

    # Student also cannot sync lesson duration
    auth.logout()
    auth.login('student_test', 'StudentPass123!')
    assert client.post(f"/learn/api/sync_lesson_duration/{ids['lesson']}", json={'duration_min': 99}).status_code == 403


def test_granular_permission_enforced_on_grading_queue(client, auth, app):
    with app.app_context():
        role_inst = Role.query.filter_by(name='instructor').first()
        perm = Permission.query.filter_by(code='grade_submissions').first()
        RolePermission.query.filter_by(role_id=role_inst.id, permission_id=perm.id).delete()
        db.session.commit()

    auth.login('inst_test', 'InstPass123!')
    assert client.get('/assess/grading-queue').status_code == 403


# --- 5. CSRF ENFORCEMENT ON PREVIOUSLY EXEMPT ENDPOINTS ---


def test_csrf_enforced_on_learning_apis(tmp_path):
    csrf_app = create_app('testing')
    csrf_app.config['WTF_CSRF_ENABLED'] = True
    csrf_app.config['UPLOAD_FOLDER'] = str(tmp_path / 'uploads')

    with csrf_app.app_context():
        db.create_all()
        role_inst = Role(name='instructor', description='Instructor')
        db.session.add(role_inst)
        db.session.flush()
        inst = User(username='csrf_inst', email='csrf@test.local', role_id=role_inst.id)
        inst.set_password('StrongPass123!')
        db.session.add(inst)
        db.session.flush()
        course = Course(
            title='CSRF Course', slug='csrf-course', description='Testing CSRF enforcement on APIs.',
            price=0.0, level='Beginner', status='published', created_by=inst.id,
        )
        db.session.add(course)
        db.session.flush()
        mod = Module(course_id=course.id, title='M1', position=1)
        db.session.add(mod)
        db.session.flush()
        lesson = Lesson(module_id=mod.id, title='L1', content='Content', position=1)
        db.session.add(lesson)
        db.session.commit()
        lesson_id = lesson.id

        c = csrf_app.test_client()
        login_page = c.get('/auth/login')
        token = _extract_csrf_token(login_page.data)
        c.post('/auth/login', data={'csrf_token': token, 'login_id': 'csrf_inst', 'password': 'StrongPass123!'})

        # Missing CSRF token -> 400 on every previously-exempt endpoint
        assert c.post('/learn/api/evaluate_code', json={'lesson_id': lesson_id, 'code': 'x=1'}).status_code == 400
        assert c.post('/learn/api/challenges/complete', json={'lesson_id': lesson_id, 'difficulty': 'basic'}).status_code == 400
        assert c.post(f'/learn/api/sync_lesson_duration/{lesson_id}', json={'duration_min': 12}).status_code == 400
        assert c.post(f'/learn/lesson/{lesson_id}/challenges', json={'language': 'python'}).status_code == 400
        assert c.post(f'/learn/lesson/{lesson_id}/challenges/reset').status_code == 400
        assert c.post(f'/learn/api/lesson/{lesson_id}/generate-challenges-template').status_code == 400

        # With valid CSRF token -> succeeds
        page = c.get(f'/learn/lesson/{lesson_id}/challenges')
        api_token = _extract_csrf_token(page.data)
        res_ok = c.post(
            f'/learn/api/sync_lesson_duration/{lesson_id}',
            json={'duration_min': 12},
            headers={'X-CSRFToken': api_token},
        )
        assert res_ok.status_code == 200

        db.session.remove()
        db.drop_all()


# --- 6. UPLOAD VALIDATION, AUTHORIZED DOWNLOAD & SECURITY HEADERS ---


def test_upload_validation_and_authorized_serving(client, auth, app, tmp_path):
    app.config['UPLOAD_FOLDER'] = str(tmp_path / 'uploads')
    _, stu2_id = _create_second_instructor_and_student(app)
    with app.app_context():
        course = Course.query.filter_by(slug='test-course-101').first()
        stu1 = User.query.filter_by(username='student_test').first()
        db.session.add(Enrollment(user_id=stu1.id, course_id=course.id, status='active'))
        assignment = Assignment(
            course_id=course.id,
            title='Secure Upload Assignment',
            instructions='Upload a real PDF.',
            due_date=datetime.now() + timedelta(days=7),
            max_points=100.0,
        )
        db.session.add(assignment)
        db.session.commit()
        assign_id = assignment.id

    auth.login('student_test', 'StudentPass123!')

    # 1. Reject disallowed .html upload (WTForms FileAllowed + no submission saved + direct save_file check)
    res_html = client.post(
        f'/assess/assignment/{assign_id}',
        data={'text': 'xss', 'file': (io.BytesIO(b'<script>alert(1)</script>'), 'evil.html')},
        content_type='multipart/form-data',
        follow_redirects=True,
    )
    assert res_html.status_code == 200
    with app.app_context():
        assert Submission.query.filter_by(assignment_id=assign_id).first() is None
        from werkzeug.datastructures import FileStorage
        from app.utils.helpers import save_file
        with pytest.raises(ValueError, match='Unsupported file type'):
            save_file(FileStorage(stream=io.BytesIO(b'<script>alert(1)</script>'), filename='evil.html'))

    # 2. Reject spoofed .pdf (HTML content with .pdf extension)
    res_spoof = client.post(
        f'/assess/assignment/{assign_id}',
        data={'text': 'spoof', 'file': (io.BytesIO(b'<html>alert</html>'), 'fake.pdf')},
        content_type='multipart/form-data',
        follow_redirects=True,
    )
    assert b'does not match its file extension' in res_spoof.data

    # 3. Accept valid PDF and store with UUID filename (not original filename)
    res_valid = client.post(
        f'/assess/assignment/{assign_id}',
        data={'text': 'legit', 'file': (io.BytesIO(b'%PDF-1.4\n%valid\n'), 'my_homework.pdf')},
        content_type='multipart/form-data',
        follow_redirects=True,
    )
    assert res_valid.status_code == 200

    with app.app_context():
        sub = Submission.query.filter_by(assignment_id=assign_id).first()
        assert sub is not None and sub.file_path is not None
        assert 'my_homework' not in sub.file_path
        upload_url = f"/static/{sub.file_path}"

    # Owner can download as attachment with nosniff + sandbox CSP
    res_owner = client.get(upload_url)
    assert res_owner.status_code == 200
    assert 'attachment' in res_owner.headers.get('Content-Disposition', '').lower()
    assert res_owner.headers.get('X-Content-Type-Options') == 'nosniff'
    assert 'sandbox' in res_owner.headers.get('Content-Security-Policy', '')

    # Other student gets 403
    auth.logout()
    auth.login('stu_two', 'StuTwoPass123!')
    assert client.get(upload_url).status_code == 403

    # Anonymous user redirects to login
    auth.logout()
    res_anon = client.get(upload_url, follow_redirects=False)
    assert res_anon.status_code == 302
    assert '/auth/login' in res_anon.headers['Location']

    # Course instructor can download
    auth.login('inst_test', 'InstPass123!')
    assert client.get(upload_url).status_code == 200


def test_security_headers_present(client):
    res = client.get('/')
    assert res.status_code == 200
    assert res.headers.get('X-Content-Type-Options') == 'nosniff'
    assert res.headers.get('X-Frame-Options') == 'DENY'
    assert res.headers.get('Referrer-Policy') == 'strict-origin-when-cross-origin'
    assert 'camera=()' in res.headers.get('Permissions-Policy', '')
