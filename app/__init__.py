import os
from datetime import datetime, timezone
from flask import Flask, render_template, session, request, send_from_directory, abort
from flask_login import login_required, current_user
from sqlalchemy import event
from sqlalchemy.engine import Engine
from werkzeug.middleware.proxy_fix import ProxyFix

from config import config_by_name, resolve_runtime_config, validate_production_config
from app.extensions import db, migrate, login_manager, csrf
from app.models.users import User, Notification
from app.models.community import Message

def create_app(config_name: str = None) -> Flask:
    """Application factory for the LMS Flask Application."""
    if not config_name:
        config_name = os.environ.get('FLASK_ENV', 'development')

    app_dir = os.path.dirname(os.path.abspath(__file__))
    app = Flask(
        __name__,
        static_folder=os.path.join(app_dir, 'static'),
        template_folder=os.path.join(app_dir, 'templates'),
    )
    app.config.from_object(config_by_name.get(config_name, config_by_name['default']))
    if config_name != 'testing':
        app.config.update(resolve_runtime_config(config_name))
    if config_name == 'production':
        validate_production_config(app.config)

    if os.environ.get('VERCEL') or os.environ.get('VERCEL_ENV') or config_name == 'production':
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

    # Ensure upload directory exists (fall back to writable temp dir on read-only serverless FS)
    try:
        os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
    except OSError:
        import tempfile
        app.config['UPLOAD_FOLDER'] = '/tmp/uploads' if os.name != 'nt' else os.path.join(tempfile.gettempdir(), 'learnhub_uploads')
        os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

    @app.route('/static/uploads/<path:filename>')
    @login_required
    def serve_uploaded_file(filename):
        """Serve authorized uploaded files safely as attachments (no inline script/HTML execution)."""
        from app.models.assessments import Submission

        normalized_rel = filename.replace('\\', '/').lstrip('/')
        if '..' in normalized_rel.split('/'):
            abort(403)
        rel_path = f"uploads/{normalized_rel}"

        if not current_user.is_admin:
            sub = Submission.query.filter_by(file_path=rel_path).first()
            is_owner = bool(sub and sub.user_id == current_user.id)
            is_course_instructor = bool(
                sub and sub.assignment and sub.assignment.course and sub.assignment.course.is_instructor(current_user.id)
            )
            if not (is_owner or is_course_instructor):
                abort(403)

        response = send_from_directory(app.config['UPLOAD_FOLDER'], normalized_rel, as_attachment=True)
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Content-Security-Policy'] = "default-src 'none'; sandbox"
        return response

    @app.after_request
    def add_security_headers(response):
        response.headers.setdefault('X-Content-Type-Options', 'nosniff')
        response.headers.setdefault('X-Frame-Options', 'DENY')
        response.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
        response.headers.setdefault('Permissions-Policy', 'camera=(), microphone=(), geolocation=()')
        if request.is_secure:
            response.headers.setdefault('Strict-Transport-Security', 'max-age=31536000; includeSubDomains')
        return response

    # Initialize extensions
    db.init_app(app)
    migrate.init_app(app, db)
    login_manager.init_app(app)
    csrf.init_app(app)

    # Enforce SQLite foreign key constraints
    with app.app_context():
        @event.listens_for(Engine, "connect")
        def set_sqlite_pragma(dbapi_connection, connection_record):
            if 'sqlite' in app.config.get('SQLALCHEMY_DATABASE_URI', ''):
                cursor = dbapi_connection.cursor()
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.close()

    # User loader for Flask-Login
    @login_manager.user_loader
    def load_user(user_id):
        return User.query.get(int(user_id))

    # Register blueprints
    from app.blueprints.auth import auth_bp
    from app.blueprints.catalog import catalog_bp
    from app.blueprints.learning import learning_bp
    from app.blueprints.assessments import assessments_bp
    from app.blueprints.community import community_bp
    from app.blueprints.commerce import commerce_bp
    from app.blueprints.admin import admin_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(catalog_bp)
    app.register_blueprint(learning_bp)
    app.register_blueprint(assessments_bp)
    app.register_blueprint(community_bp)
    app.register_blueprint(commerce_bp)
    app.register_blueprint(admin_bp)

    # Jinja template filter for YouTube video embedding
    from app.utils.helpers import extract_youtube_id
    @app.template_filter('youtube_embed')
    def youtube_embed_filter(text):
        video_id = extract_youtube_id(text)
        return f"https://www.youtube.com/embed/{video_id}" if video_id else None

    @app.template_filter('youtube_id')
    def youtube_id_filter(text):
        return extract_youtube_id(text) or ''

    # Jinja template filter for human-friendly video duration formatting
    @app.template_filter('format_duration')
    def format_duration_filter(minutes):
        """Format duration in minutes into a clean string (e.g. 18m, 1h 15m, 4h 27m)."""
        if not minutes or minutes <= 0:
            return "0 mins"
        try:
            mins = int(minutes)
        except (ValueError, TypeError):
            return f"{minutes} mins"
        if mins < 60:
            return f"{mins} mins"
        hours = mins // 60
        rem = mins % 60
        if rem == 0:
            return f"{hours} hr" if hours == 1 else f"{hours} hrs"
        return f"{hours}h {rem}m"

    @app.before_request
    def check_live_preview():
        if request.args.get('preview') == '1':
            session['live_preview'] = True
        elif request.args.get('exit_preview') == '1':
            session.pop('live_preview', None)

    # Context processors for global navbar indicators
    @app.context_processor
    def inject_global_data():
        from flask_login import current_user
        from flask import url_for
        from app.models.catalog import Course, Category, Roadmap
        from app.models.content import Wishlist
        is_preview = bool((request.args.get('preview') == '1' or session.get('live_preview')) and request.blueprint != 'admin')
        preview_qs = '?preview=1' if is_preview else ''
        cart_count = len(session.get('cart', []))
        unread_notifs = 0
        unread_msgs = 0
        wishlist_count = 0
        recent_notifs = []
        recent_msgs = []
        resume_learning = None
        pending_grading_count = 0

        if current_user.is_authenticated:
            unread_notifs = Notification.query.filter_by(user_id=current_user.id, is_read=False).count()
            unread_msgs = Message.query.filter_by(recipient_id=current_user.id, is_read=False).count()
            recent_notifs = Notification.query.filter_by(user_id=current_user.id).order_by(Notification.created_at.desc()).limit(4).all()
            recent_msgs = Message.query.filter_by(recipient_id=current_user.id).order_by(Message.created_at.desc()).limit(4).all()
            wishlist_count = Wishlist.query.filter_by(user_id=current_user.id).count()

            # 1. Resume Learning Quick Action for Students
            try:
                from app.models.content import Enrollment, LessonProgress
                active_enr = Enrollment.query.filter_by(user_id=current_user.id, status='active').order_by(Enrollment.progress_pct.desc(), Enrollment.enrolled_at.desc()).first()
                if not active_enr:
                    active_enr = Enrollment.query.filter(Enrollment.user_id == current_user.id, Enrollment.progress_pct < 100).order_by(Enrollment.enrolled_at.desc()).first()

                if active_enr and active_enr.course:
                    c = active_enr.course
                    completed_ids = {lp.lesson_id for lp in LessonProgress.query.filter_by(enrollment_id=active_enr.id, is_completed=True).all()}
                    all_lessons = [l for m in c.modules for l in m.lessons]
                    target_lesson = next((l for l in all_lessons if l.id not in completed_ids), None)
                    if not target_lesson and all_lessons:
                        target_lesson = all_lessons[0]

                    if target_lesson:
                        resume_learning = {
                            'course_id': c.id,
                            'course_title': c.title,
                            'lesson_id': target_lesson.id,
                            'lesson_title': target_lesson.title,
                            'progress_pct': int(round(active_enr.progress_pct)),
                            'url': url_for('learning.lesson_player', lesson_id=target_lesson.id)
                        }
            except Exception:
                resume_learning = None

            # 2. Grading Queue Badge for Instructors & Admins
            try:
                if current_user.is_instructor or current_user.is_admin:
                    from app.models.assessments import Submission, Assignment
                    from app.models.content import CourseInstructor
                    if current_user.is_admin:
                        pending_grading_count = Submission.query.filter_by(status='submitted').count()
                    else:
                        inst_course_ids = [c.id for c in Course.query.filter_by(created_by=current_user.id).all()]
                        inst_course_ids += [ci.course_id for ci in CourseInstructor.query.filter_by(user_id=current_user.id).all()]
                        if inst_course_ids:
                            pending_grading_count = Submission.query.join(Assignment).filter(
                                Assignment.course_id.in_(inst_course_ids),
                                Submission.status == 'submitted'
                            ).count()
            except Exception:
                pending_grading_count = 0

        try:
            courses = Course.query.filter_by(status='published', is_active=True).with_entities(Course.title).all()
            course_titles = [c.title for c in courses]
        except Exception:
            course_titles = []
        try:
            navbar_categories = Category.query.order_by(Category.name).all()
        except Exception:
            navbar_categories = []
        try:
            navbar_roadmaps = Roadmap.query.filter_by(is_active=True).order_by(Roadmap.id).all()
        except Exception:
            navbar_roadmaps = []
        return {
            'is_preview': is_preview,
            'preview_qs': preview_qs,
            'cart_count': cart_count,
            'wishlist_count': wishlist_count,
            'unread_notifications_count': unread_notifs,
            'unread_messages_count': unread_msgs,
            'navbar_recent_notifications': recent_notifs,
            'navbar_recent_messages': recent_msgs,
            'navbar_categories': navbar_categories,
            'navbar_roadmaps': navbar_roadmaps,
            'resume_learning': resume_learning,
            'pending_grading_count': pending_grading_count,
            'current_year': datetime.now().year,
            'navbar_course_titles': course_titles
        }

    # Error Handlers
    @app.errorhandler(403)
    def forbidden(e):
        return render_template('errors/403.html'), 403

    @app.errorhandler(404)
    def not_found(e):
        return render_template('errors/404.html'), 404

    @app.errorhandler(500)
    def internal_error(e):
        db.session.rollback()
        return render_template('errors/500.html'), 500

    return app
