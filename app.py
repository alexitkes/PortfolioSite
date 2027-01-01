import html
import os
import re

import click
from flask import Flask, request
from markupsafe import Markup
from sqlalchemy import inspect, text

from config import Config
from extensions import csrf, db, login_manager


def _ensure_database(app: Flask) -> None:
    """Создаёт таблицы базы данных, если они ещё не существуют."""
    with app.app_context():
        db.create_all()


def _run_light_migrations(app: Flask) -> None:
    """Добавляет недостающие колонки в уже существующую БД (без Alembic)."""
    with app.app_context():
        inspector = inspect(db.engine)
        tables = set(inspector.get_table_names())

        if 'profile' in tables:
            columns = {column['name'] for column in inspector.get_columns('profile')}
            if 'avatar' not in columns:
                with db.engine.begin() as conn:
                    conn.execute(
                        text("ALTER TABLE profile ADD COLUMN avatar VARCHAR(255) DEFAULT ''")
                    )

        if 'assistant_queries' in tables:
            columns = {
                column['name'] for column in inspector.get_columns('assistant_queries')
            }
            if 'status' not in columns:
                with db.engine.begin() as conn:
                    conn.execute(
                        text(
                            "ALTER TABLE assistant_queries "
                            "ADD COLUMN status VARCHAR(16) DEFAULT 'success'"
                        )
                    )


def _format_paragraphs(text: str) -> Markup:
    """Форматирует многострочный текст для вывода в HTML.

    Одинарные переводы строк превращаются в ``<br>``, а пустые строки
    (два перевода строки подряд) — в отдельный абзац с вертикальным отступом.
    Текст предварительно экранируется, поэтому HTML-инъекция невозможна.
    """
    if not text:
        return Markup('')
    normalized = text.replace('\r\n', '\n').replace('\r', '\n')
    escaped = html.escape(normalized)
    blocks = re.split(r'\n[ \t]*\n', escaped)
    parts = []
    for block in blocks:
        block = block.strip('\n')
        if not block.strip():
            continue
        parts.append('<p>' + block.replace('\n', '<br>') + '</p>')
    return Markup(''.join(parts))


def create_app(config_class: type = Config) -> Flask:
    app = Flask(__name__)
    app.config.from_object(config_class)

    os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

    # Инициализация расширений
    db.init_app(app)
    login_manager.init_app(app)
    csrf.init_app(app)

    login_manager.login_view = 'admin.login'
    login_manager.login_message = 'Для доступа к админ-панели необходимо войти.'
    login_manager.login_message_category = 'warning'

    from models import User

    @login_manager.user_loader
    def load_user(user_id):
        return db.session.get(User, int(user_id))

    # Blueprint-ы
    from views.admin import admin_bp
    from views.api import api_bp
    from views.main import main_bp

    app.register_blueprint(main_bp)
    app.register_blueprint(api_bp)
    app.register_blueprint(admin_bp, url_prefix='/admin')

    from models import Profile

    @app.context_processor
    def inject_globals():
        """Делает профиль и счётчик непрочитанных сообщений доступными в шаблонах."""
        from models import Message

        unread = 0
        if request.path.startswith('/admin'):
            unread = Message.query.filter_by(is_read=False).count()
        return {'profile': Profile.get_solo(), 'unread_messages': unread}

    # Фильтр для форматирования многострочного текста (описания проектов)
    app.jinja_env.filters['paragraphs'] = _format_paragraphs

    # Автоматически создаём базу данных при старте приложения,
    # если она ещё не существует, и дополняем её недостающими колонками.
    _ensure_database(app)
    _run_light_migrations(app)

    _register_cli(app)
    return app


def _register_cli(app: Flask) -> None:
    """Регистрирует CLI-команды для управления базой данных."""

    @app.cli.command('init-db')
    def init_db():
        """Создаёт все таблицы базы данных."""
        db.create_all()
        click.echo('База данных инициализирована.')

    @app.cli.command('create-admin')
    @click.option('--username', prompt=True, help='Логин администратора')
    @click.option(
        '--password',
        prompt=True,
        hide_input=True,
        confirmation_prompt=True,
        help='Пароль администратора',
    )
    def create_admin(username, password):
        """Создаёт или обновляет администратора, при необходимости создавая базу."""
        from models import User

        # Создаём базу данных, если она ещё не существует.
        db.create_all()

        user = User.query.filter_by(username=username).first()
        if user is None:
            user = User(username=username)
            db.session.add(user)
        user.set_password(password)
        db.session.commit()
        click.echo(f'Администратор «{username}» сохранён.')

    @app.cli.command('seed')
    def seed():
        """Наполняет базу демонстрационными данными."""
        from models import Profile, Project, Service, Specialization

        profile = Profile.get_solo()
        if not profile.niche:
            profile.full_name = 'Иван Фрилансер'
            profile.headline = 'Full-stack разработчик и технический консультант'
            profile.niche = 'Разработка веб-приложений и автоматизация для малого бизнеса'
            profile.benefit = (
                'Помогаю бизнесу запускать продукты быстрее: беру на себя '
                'проектирование, разработку и поддержку, экономя ваше время и бюджет.'
            )
            profile.about = 'Более 5 лет создаю веб-сервисы на Python и JavaScript.'
            profile.email = 'hello@example.com'
            profile.telegram = '@freelancer'
            profile.github = 'https://github.com/example'

        if Specialization.query.count() == 0:
            db.session.add_all([
                Specialization(
                    name='Веб-разработка на Python/Flask',
                    description='Создание серверных приложений, API и админ-панелей.',
                    is_primary=True,
                    position=0,
                ),
                Specialization(
                    name='Frontend на Bootstrap',
                    description='Адаптивная вёрстка и интерактивные интерфейсы.',
                    is_primary=False,
                    position=1,
                ),
                Specialization(
                    name='Интеграции и автоматизация',
                    description='Подключение внешних сервисов, парсеры, скрипты.',
                    is_primary=False,
                    position=2,
                ),
            ])

        if Service.query.count() == 0:
            db.session.add_all([
                Service(
                    name='Разработка сайтов',
                    description='Лендинги, корпоративные сайты и интернет-магазины под ключ.',
                    position=0,
                ),
                Service(
                    name='Веб-приложения',
                    description='Разработка сервисов и личных кабинетов на Python/Flask.',
                    position=1,
                ),
                Service(
                    name='Чат-боты и автоматизация',
                    description='Телеграм-боты, интеграции и автоматизация бизнес-процессов.',
                    position=2,
                ),
            ])

        if Project.query.count() == 0:
            db.session.add_all([
                Project(
                    title='Портфолио-сайт фрилансера',
                    description='Сайт-визитка с бэкендом на Flask и админ-панелью.',
                    repo_url='https://github.com/example/portfolio',
                    site_url='https://example.com',
                    position=0,
                ),
                Project(
                    title='Телеграм-бот для записи клиентов',
                    description='Бот с интеграцией Google Calendar и напоминаниями.',
                    repo_url='https://gitlab.com/example/booking-bot',
                    position=1,
                ),
            ])

        db.session.commit()
        click.echo('Демонстрационные данные добавлены.')


app = create_app()


if __name__ == '__main__':
    app.run(debug=True)
