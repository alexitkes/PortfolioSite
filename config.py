import os

from dotenv import load_dotenv

BASE_DIR = os.path.abspath(os.path.dirname(__file__))

# Загружаем переменные окружения из .env (если файл существует).
load_dotenv(os.path.join(BASE_DIR, '.env'))


def _env_non_negative_int(name: str, default: int) -> int:
    """Читает целое неотрицательное число из окружения с запасным значением."""
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value >= 0 else default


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

    # Ограничения частоты запросов к чат-боту с одного IP-адреса.
    # Значение 0 отключает соответствующее ограничение.
    CHAT_RATE_LIMIT_PER_MINUTE = _env_non_negative_int(
        'CHAT_RATE_LIMIT_PER_MINUTE', 10
    )
    CHAT_RATE_LIMIT_PER_DAY = _env_non_negative_int(
        'CHAT_RATE_LIMIT_PER_DAY', 100
    )

    # Безопасность
    WTF_CSRF_TIME_LIMIT = None
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
