from datetime import datetime
from urllib.parse import urlparse

from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from extensions import db


class User(UserMixin, db.Model):
    """Администратор сайта."""

    __tablename__ = 'users'

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(64), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)

    def set_password(self, password: str) -> None:
        self.password_hash = generate_password_hash(password)

    def check_password(self, password: str) -> bool:
        return check_password_hash(self.password_hash, password)

    def __repr__(self) -> str:
        return f'<User {self.username}>'


class Profile(db.Model):
    """Единственная запись с данными главной страницы (личный бренд)."""

    __tablename__ = 'profile'

    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(120), default='')
    headline = db.Column(db.String(200), default='')
    niche = db.Column(db.Text, default='')
    benefit = db.Column(db.Text, default='')
    about = db.Column(db.Text, default='')
    email = db.Column(db.String(120), default='')
    phone = db.Column(db.String(60), default='')
    telegram = db.Column(db.String(120), default='')
    github = db.Column(db.String(255), default='')
    avatar = db.Column(db.String(255), default='')
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    @staticmethod
    def get_solo() -> 'Profile':
        """Возвращает единственный профиль, создавая его при необходимости."""
        profile = Profile.query.first()
        if profile is None:
            profile = Profile()
            db.session.add(profile)
            db.session.commit()
        return profile


class Specialization(db.Model):
    """Специализация (навык) фрилансера. Одна из них может быть основной."""

    __tablename__ = 'specializations'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text, default='')
    is_primary = db.Column(db.Boolean, default=False, nullable=False)
    position = db.Column(db.Integer, default=0)

    def __repr__(self) -> str:
        return f'<Specialization {self.name}>'


class Service(db.Model):
    """Услуга фрилансера: название и описание."""

    __tablename__ = 'services'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    description = db.Column(db.Text, default='')
    position = db.Column(db.Integer, default=0)

    def __repr__(self) -> str:
        return f'<Service {self.name}>'


class Project(db.Model):
    """Реализованный проект. Обязательно только название."""

    __tablename__ = 'projects'

    id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    description = db.Column(db.Text, default='')
    repo_url = db.Column(db.String(500), default='')
    site_url = db.Column(db.String(500), default='')
    position = db.Column(db.Integer, default=0)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    screenshots = db.relationship(
        'Screenshot',
        backref='project',
        cascade='all, delete-orphan',
        order_by='Screenshot.position',
    )

    @property
    def repo_host(self) -> str:
        """Определяет хостинг репозитория (GitHub / GitLab) по URL."""
        if not self.repo_url:
            return ''
        host = urlparse(self.repo_url).netloc.lower()
        if 'github' in host:
            return 'GitHub'
        if 'gitlab' in host:
            return 'GitLab'
        return 'Репозиторий'

    @property
    def cover(self):
        """Первый скриншот проекта (обложка карточки)."""
        return self.screenshots[0] if self.screenshots else None

    def __repr__(self) -> str:
        return f'<Project {self.title}>'


class Screenshot(db.Model):
    """Скриншот проекта."""

    __tablename__ = 'screenshots'

    id = db.Column(db.Integer, primary_key=True)
    project_id = db.Column(
        db.Integer,
        db.ForeignKey('projects.id', ondelete='CASCADE'),
        nullable=False,
    )
    filename = db.Column(db.String(255), nullable=False)
    caption = db.Column(db.String(255), default='')
    position = db.Column(db.Integer, default=0)

    def __repr__(self) -> str:
        return f'<Screenshot {self.filename}>'


class Message(db.Model):
    """Сообщение обратной связи от посетителя сайта."""

    __tablename__ = 'messages'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120), nullable=False)
    phone = db.Column(db.String(60), nullable=False)
    subject = db.Column(db.String(200), nullable=False)
    body = db.Column(db.Text, nullable=False)
    is_read = db.Column(db.Boolean, default=False, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    read_at = db.Column(db.DateTime, nullable=True)

    def __repr__(self) -> str:
        return f'<Message {self.subject}>'


class ChatMessage(db.Model):
    """Реплика диалога с RAG-ассистентом.

    История привязана к сессии браузера (``session_id``), что позволяет
    каждому посетителю вести отдельный диалог. Роли совпадают с форматом
    OpenAI: ``user`` для вопроса и ``assistant`` для ответа модели.
    """

    __tablename__ = 'chat_messages'

    id = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.String(64), index=True, nullable=False)
    role = db.Column(db.String(16), nullable=False)
    content = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    def __repr__(self) -> str:
        return f'<ChatMessage {self.session_id} {self.role}>'


class AssistantQuery(db.Model):
    """Журнал обращений пользователей к ИИ-ассистенту.

    В отличие от :class:`ChatMessage` (история диалога конкретной сессии),
    эта таблица фиксирует каждое обращение к ассистенту для аналитики:
    момент обращения, IP-адрес пользователя, текст вопроса и ответа,
    статус обработки (успех или ошибка) и время, за которое ассистент
    сформировал ответ. При ошибке поле ответа остаётся пустым.
    """

    __tablename__ = 'assistant_queries'

    # Возможные значения столбца status.
    STATUS_SUCCESS = 'success'
    STATUS_ERROR = 'error'

    id = db.Column(db.Integer, primary_key=True)
    # Момент обращения пользователя к ассистенту.
    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    # IP-адрес пользователя (до 45 символов — с запасом под IPv6).
    ip_address = db.Column(db.String(45), default='')
    question = db.Column(db.Text, nullable=False)
    # Текст ответа; при ошибке обращения остаётся пустым.
    answer = db.Column(db.Text, default='', nullable=False)
    # Время ответа ассистента в миллисекундах.
    response_time_ms = db.Column(db.Integer, default=0)
    # Статус обработки обращения: 'success' или 'error'.
    status = db.Column(db.String(16), default=STATUS_SUCCESS, nullable=False)

    def __repr__(self) -> str:
        return f'<AssistantQuery {self.created_at} {self.ip_address} {self.status}>'
