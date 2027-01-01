from functools import wraps
from flask import abort, flash, redirect, url_for, request
from flask_login import current_user
from app.extensions import db
from app.models.catalog import Course
from app.models.content import Lesson, Enrollment
from app.models.assessments import Rubric


def role_required(*role_names):
    """Decorator to require that current_user has one of the specified roles."""
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if not current_user.is_authenticated:
                flash('Please log in to access this page.', 'warning')
                return redirect(url_for('auth.login', next=request.url))
            user_role = current_user.role.name.lower() if current_user.role else ''
            allowed_roles = [r.lower() for r in role_names]
            if user_role not in allowed_roles and not current_user.is_admin:
                flash('You do not have permission to view this resource.', 'danger')
                abort(403)
            return f(*args, **kwargs)
        return decorated_function
    return decorator


def permission_required(*perm_codes):
    """Decorator enforcing granular Permission/RolePermission codes (admins always allowed)."""
    def decorator(f):
        @wraps(f)
        def decorated_function(*args, **kwargs):
            if not current_user.is_authenticated:
                flash('Please log in to access this page.', 'warning')
                return redirect(url_for('auth.login', next=request.url))
            if current_user.is_admin:
                return f(*args, **kwargs)
            if not any(current_user.has_permission(code) for code in perm_codes):
                flash('You do not have permission to perform this action.', 'danger')
                abort(403)
            return f(*args, **kwargs)
        return decorated_function
    return decorator


def instructor_or_admin_required(f):
    """Requires user to be either an instructor or an admin."""
    return role_required('instructor', 'admin')(f)


def admin_required(f):
    """Requires user to be an admin."""
    return role_required('admin')(f)


def instructor_course_owner_required(f):
    """
    Decorator for views with course_id in kwargs.
    Checks that an instructor owns or is assigned to this course,
    or current_user is an admin.
    """
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated:
            flash('Please log in to continue.', 'warning')
            return redirect(url_for('auth.login', next=request.url))

        course_id = kwargs.get('course_id') or kwargs.get('id')
        if not course_id:
            abort(404)
        course = db.session.get(Course, course_id)
        if not course:
            abort(404)
        if current_user.is_admin:
            return f(*args, **kwargs)
        if not course.is_instructor(current_user.id):
            flash('You do not have permission to modify this course.', 'danger')
            abort(403)
        return f(*args, **kwargs)
    return decorated_function


def lesson_owner_required(f):
    """Require admin or instructor assigned to the lesson's owning course."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated:
            flash('Please log in to continue.', 'warning')
            return redirect(url_for('auth.login', next=request.url))

        lesson_id = kwargs.get('lesson_id')
        if not lesson_id:
            abort(404)
        lesson = db.session.get(Lesson, lesson_id)
        if not lesson:
            abort(404)
        course = lesson.module.course
        if current_user.is_admin or course.is_instructor(current_user.id):
            return f(*args, **kwargs)
        flash('You do not have permission to modify this lesson.', 'danger')
        abort(403)
    return decorated_function


def lesson_enrolled_or_staff_required(f):
    """Require enrollment in the lesson's course, or course instructor/admin status."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated:
            flash('Please log in to continue.', 'warning')
            return redirect(url_for('auth.login', next=request.url))

        lesson_id = kwargs.get('lesson_id')
        if lesson_id is None:
            data = request.get_json(silent=True) or {}
            lesson_id = data.get('lesson_id')

        is_api = request.is_json or request.path.startswith('/learn/api/') or request.headers.get('Accept') == 'application/json'
        if not lesson_id:
            if is_api:
                return {'passed': False, 'error': 'Missing lesson_id', 'message': 'Missing lesson_id'}, 400
            abort(404)

        try:
            lesson_id_int = int(lesson_id)
        except (TypeError, ValueError):
            if is_api:
                return {'passed': False, 'error': 'Invalid lesson_id', 'message': 'Invalid lesson_id'}, 400
            abort(404)

        lesson = db.session.get(Lesson, lesson_id_int)
        if not lesson:
            if is_api:
                return {'passed': False, 'error': 'Lesson not found', 'message': 'Lesson not found'}, 404
            abort(404)

        course = lesson.module.course
        if current_user.is_admin or course.is_instructor(current_user.id):
            return f(*args, **kwargs)

        enrollment = Enrollment.query.filter_by(user_id=current_user.id, course_id=course.id).first()
        if enrollment:
            return f(*args, **kwargs)

        if is_api:
            return {'error': 'Enrollment required.', 'message': 'You must be enrolled in this course to access this lesson.'}, 403
        flash('You must be enrolled in this course to access this resource.', 'warning')
        return redirect(url_for('catalog.detail', course_id=course.id))
    return decorated_function


def rubric_owner_required(f):
    """Require admin or the instructor who created the rubric."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not current_user.is_authenticated:
            flash('Please log in to continue.', 'warning')
            return redirect(url_for('auth.login', next=request.url))

        rubric_id = kwargs.get('rubric_id')
        if not rubric_id:
            abort(404)
        rubric = db.session.get(Rubric, rubric_id)
        if not rubric:
            abort(404)
        if current_user.is_admin or rubric.created_by == current_user.id:
            return f(*args, **kwargs)
        flash('You do not have permission to modify this rubric.', 'danger')
        abort(403)
    return decorated_function
