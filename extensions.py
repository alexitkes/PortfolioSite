"""Расширения приложения: база данных и CSRF-защита для Quart."""

from __future__ import annotations

import hashlib
import hmac
import os
from typing import Any, Callable, Optional, Union

from itsdangerous import BadData, SignatureExpired, URLSafeTimedSerializer
from quart import Blueprint, current_app, g, request, session
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    create_engine,
)
from sqlalchemy.orm import (
    DeclarativeBase,
    Query as _Query,
    relationship,
    scoped_session,
    sessionmaker,
)
from werkzeug.exceptions import BadRequest
from wtforms import ValidationError


# --------------------------------------------------------------------------- #
# База данных (SQLAlchemy без Flask-расширения)
# --------------------------------------------------------------------------- #
class Query(_Query):
    """Query с дополнительным методом ``get_or_404``."""

    def get_or_404(self, ident: Any, description: Optional[str] = None):
        entity = self.column_descriptions[0]['entity']
        obj = self.session.get(entity, ident)
        if obj is None:
            from quart import abort

            abort(404, description=description)
        return obj


_session_factory = scoped_session(sessionmaker(query_cls=Query))


class Base(DeclarativeBase):
    pass


Base.query = _session_factory.query_property(query_cls=Query)


class DB:
    """Минимальная обёртка над SQLAlchemy для работы с Quart."""

    def __init__(self) -> None:
        self.Model = Base
        self.Column = Column
        self.Integer = Integer
        self.String = String
        self.Text = Text
        self.Boolean = Boolean
        self.DateTime = DateTime
        self.ForeignKey = ForeignKey
        self.relationship = staticmethod(relationship)
        self.session = _session_factory
        self.engine = None

    def init_app(self, app) -> None:
        uri = app.config['SQLALCHEMY_DATABASE_URI']
        connect_args = {}
        if uri.startswith('sqlite'):
            connect_args['check_same_thread'] = False
        engine = create_engine(uri, connect_args=connect_args)
        self.engine = engine
        self.session.configure(bind=engine)
        app.extensions['db'] = self

        @app.teardown_appcontext
        async def shutdown_session(exception=None) -> None:
            self.session.remove()

    def create_all(self) -> None:
        Base.metadata.create_all(self.engine)

    def drop_all(self) -> None:
        Base.metadata.drop_all(self.engine)


db = DB()


# --------------------------------------------------------------------------- #
# CSRF-защита
# --------------------------------------------------------------------------- #
CSRF_SUBMIT_METHODS = {'POST', 'PUT', 'PATCH', 'DELETE'}
CSRF_HEADERS = ['X-CSRFToken', 'X-CSRF-Token']


class CSRFError(BadRequest):
    description = 'CSRF validation failed.'


def _csrf_config(value: Any, name: str, default: Any = None) -> Any:
    if value is not None:
        return value
    return current_app.config.get(name, default)


def generate_csrf(
    secret_key: Optional[Any] = None,
    token_key: Optional[str] = None,
) -> str:
    """Генерирует CSRF-токен, привязанный к текущей сессии."""
    secret_key = _csrf_config(secret_key, 'WTF_CSRF_SECRET_KEY', current_app.secret_key)
    field_name = _csrf_config(token_key, 'WTF_CSRF_FIELD_NAME', 'csrf_token')

    cache = getattr(g, '_csrf_tokens', None)
    if cache is None:
        cache = {}
        g._csrf_tokens = cache
    if field_name in cache:
        return cache[field_name]

    if field_name not in session:
        session[field_name] = hashlib.sha1(os.urandom(64)).hexdigest()

    serial = URLSafeTimedSerializer(secret_key, salt='wtf-csrf-token')
    token = serial.dumps(session[field_name])
    cache[field_name] = token
    return token


def validate_csrf(
    data: Any,
    secret_key: Optional[Any] = None,
    time_limit: Optional[int] = None,
    token_key: Optional[str] = None,
) -> None:
    """Проверяет CSRF-токен, выбрасывая ``ValidationError`` при ошибке."""
    secret_key = _csrf_config(secret_key, 'WTF_CSRF_SECRET_KEY', current_app.secret_key)
    field_name = _csrf_config(token_key, 'WTF_CSRF_FIELD_NAME', 'csrf_token')
    if time_limit is None:
        time_limit = current_app.config.get('WTF_CSRF_TIME_LIMIT', 3600)

    if not data:
        raise ValidationError('The CSRF token is missing.')
    if field_name not in session:
        raise ValidationError('The CSRF session token is missing.')

    serial = URLSafeTimedSerializer(secret_key, salt='wtf-csrf-token')
    try:
        token = serial.loads(data, max_age=time_limit)
    except SignatureExpired as error:
        raise ValidationError('The CSRF token has expired.') from error
    except BadData as error:
        raise ValidationError('The CSRF token is invalid.') from error

    if not hmac.compare_digest(session[field_name], token):
        raise ValidationError('The CSRF tokens do not match.')


class CSRFProtect:
    """Защита от CSRF для изменяющих запросов Quart."""

    def __init__(self, app=None) -> None:
        self._exempt_views: set[str] = set()
        self._exempt_blueprints: set[str] = set()
        if app is not None:
            self.init_app(app)

    def init_app(self, app) -> None:
        app.extensions['csrf'] = self
        app.jinja_env.globals['csrf_token'] = generate_csrf
        app.context_processor(lambda: {'csrf_token': generate_csrf})

        @app.before_request
        async def csrf_protect() -> None:
            if not current_app.config.get('WTF_CSRF_ENABLED', True):
                return
            if not current_app.config.get('WTF_CSRF_CHECK_DEFAULT', True):
                return
            if request.method not in current_app.config.get(
                'WTF_CSRF_METHODS', CSRF_SUBMIT_METHODS
            ):
                return
            if not request.endpoint:
                return
            if request.blueprint in self._exempt_blueprints:
                return
            view = current_app.view_functions.get(request.endpoint)
            if view is None:
                return
            dest = f'{view.__module__}.{view.__name__}'
            if dest in self._exempt_views:
                return
            await self.protect()

    async def protect(self) -> None:
        field_name = current_app.config.get('WTF_CSRF_FIELD_NAME', 'csrf_token')
        headers = current_app.config.get('WTF_CSRF_HEADERS', CSRF_HEADERS)

        token = None
        if request.method in CSRF_SUBMIT_METHODS:
            form = await request.form
            token = form.get(field_name)
            if not token:
                for key in form:
                    if key.endswith(field_name):
                        token = form[key]
                        if token:
                            break
        if not token:
            for header_name in headers:
                token = request.headers.get(header_name)
                if token:
                    break

        try:
            validate_csrf(token)
        except ValidationError as error:
            raise CSRFError(str(error)) from error
        g.csrf_valid = True

    def exempt(
        self, view: Union[Blueprint, Callable, str]
    ) -> Union[Blueprint, Callable, str]:
        if isinstance(view, Blueprint):
            self._exempt_blueprints.add(view.name)
        elif isinstance(view, str):
            self._exempt_views.add(view)
        else:
            self._exempt_views.add(f'{view.__module__}.{view.__name__}')
        return view


csrf = CSRFProtect()
