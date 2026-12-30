import os

BASE_DIR = os.path.abspath(os.path.dirname(__file__))


class Config:
    """Базовая конфигурация приложения."""

    SECRET_KEY = os.environ.get('SECRET_KEY', 'dev-secret-key-change-me-in-production')

    SQLALCHEMY_DATABASE_URI = os.environ.get(
        'DATABASE_URL',
        'sqlite:///' + os.path.join(BASE_DIR, 'portfolio.db'),
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Медиафайлы (скриншоты проектов)
    MEDIA_FOLDER = os.path.join(BASE_DIR, 'media')
    UPLOAD_FOLDER = os.path.join(MEDIA_FOLDER, 'uploads')
    ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp'}
    MAX_CONTENT_LENGTH = 16 * 1024 * 1024  # 16 МБ на запрос

    # Безопасность
    WTF_CSRF_TIME_LIMIT = None
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
