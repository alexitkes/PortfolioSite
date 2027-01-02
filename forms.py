"""Формы Quart-WTForms и валидаторы загружаемых файлов."""

from __future__ import annotations

import logging
from typing import Any, Dict, Optional, Union

from markupsafe import Markup
from quart import current_app, g, request, session
from quart.datastructures import FileStorage
from werkzeug.datastructures import CombinedMultiDict, ImmutableMultiDict, MultiDict
from wtforms import (
    BooleanField,
    Field,
    Form,
    PasswordField,
    StringField,
    SubmitField,
    TextAreaField,
    ValidationError,
)
from wtforms import widgets
from wtforms.csrf.core import CSRF
from wtforms.meta import DefaultMeta
from wtforms.widgets import HiddenInput
from wtforms.validators import DataRequired, Email, Length, Optional as OptionalValidator, URL

from extensions import generate_csrf, validate_csrf


IMAGE_EXTENSIONS = ['png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp']

logger = logging.getLogger('Quart-WTF')

_Auto = object()
SUBMIT_METHODS = {'POST', 'PUT', 'PATCH', 'DELETE'}


def _is_submitted() -> bool:
    return bool(request) and request.method in SUBMIT_METHODS


async def _get_formdata() -> Union[CombinedMultiDict, ImmutableMultiDict, MultiDict, None]:
    req_files = await request.files
    req_form = await request.form

    if req_files:
        return CombinedMultiDict((req_files, req_form))
    if req_form:
        return req_form
    if request.is_json:
        req_json = await request.get_json()
        if req_json:
            return ImmutableMultiDict(req_json)
    return None


class _QuartFormCSRF(CSRF):
    """CSRF-валидация WTForms на основе сессии Quart."""

    def setup_form(self, form):
        self.meta = form.meta
        return super().setup_form(form)

    def generate_csrf_token(self, csrf_token_field):
        return generate_csrf()

    def validate_csrf_token(self, form, field):
        if getattr(g, 'csrf_valid', False):
            return
        try:
            validate_csrf(data=field.data)
        except ValidationError as error:
            logger.info(str(error))
            raise


class QuartFormMeta(DefaultMeta):
    csrf_class = _QuartFormCSRF
    csrf_context = session

    @property
    def csrf(self) -> bool:
        return current_app.config.get('WTF_CSRF_ENABLED', True)

    @property
    def csrf_secret(self) -> Any:
        return current_app.config.get('WTF_CSRF_SECRET_KEY', current_app.secret_key)

    @property
    def csrf_field_name(self) -> str:
        return current_app.config.get('WTF_CSRF_FIELD_NAME', 'csrf_token')

    @property
    def csrf_time_limit(self) -> Optional[int]:
        return current_app.config.get('WTF_CSRF_TIME_LIMIT', 3600)


class QuartForm(Form):
    """Аналог FlaskForm для Quart с асинхронным чтением данных запроса."""

    Meta = QuartFormMeta

    @classmethod
    async def create_form(
        cls,
        formdata: Any = _Auto,
        obj: Optional[Any] = None,
        prefix: str = '',
        data: Optional[Dict[str, Any]] = None,
        meta: Optional[Dict[str, Any]] = None,
        **kwargs,
    ) -> 'QuartForm':
        if formdata is _Auto:
            if _is_submitted():
                formdata = await _get_formdata()
            else:
                formdata = None
        return cls(formdata, obj, prefix, data, meta, **kwargs)

    def is_submitted(self) -> bool:
        return _is_submitted()

    def validate_on_submit(self, extra_validators=None) -> bool:
        return self.is_submitted() and self.validate(extra_validators=extra_validators)

    def hidden_tag(self, *fields) -> Markup:
        def hidden_fields(fields):
            for field in fields:
                if isinstance(field, str):
                    field = getattr(self, field, None)
                if field is None or not isinstance(field.widget, HiddenInput):
                    continue
                yield field

        return Markup(
            '\n'.join(str(field) for field in hidden_fields(fields or self))
        )


class FileField(Field):
    """Поле файла с поддержкой Quart ``FileStorage``."""

    widget = widgets.FileInput()

    def _value(self):
        return False

    def process_formdata(self, valuelist) -> None:
        valuelist = (x for x in valuelist if isinstance(x, FileStorage) and x)
        data = next(valuelist, None)
        if data is not None:
            self.data = data
        else:
            self.raw_data = ()


class MultipleFileField(FileField):
    """Поле для загрузки нескольких файлов."""

    widget = widgets.FileInput(multiple=True)

    def process_formdata(self, valuelist) -> None:
        self.data = [x for x in valuelist if isinstance(x, FileStorage) and x]


class FileAllowed:
    """Проверяет расширение загруженного файла (или списка файлов)."""

    def __init__(self, upload_set, message: Optional[str] = None) -> None:
        self.upload_set = [ext.lower().lstrip('.') for ext in upload_set]
        self.message = message

    def __call__(self, form, field) -> None:
        data = field.data
        files = data if isinstance(data, (list, tuple)) else [data]
        for file in files:
            if not isinstance(file, FileStorage) or not file:
                continue
            filename = (file.filename or '').lower()
            if not any(filename.endswith('.' + ext) for ext in self.upload_set):
                raise ValidationError(
                    self.message
                    or 'File does not have an approved extension: '
                    + ', '.join(self.upload_set)
                )


class LoginForm(QuartForm):
    username = StringField('Логин', validators=[DataRequired(), Length(max=64)])
    password = PasswordField('Пароль', validators=[DataRequired()])
    submit = SubmitField('Войти')


class ProfileForm(QuartForm):
    full_name = StringField('Имя', validators=[OptionalValidator(), Length(max=120)])
    headline = StringField('Короткий заголовок', validators=[OptionalValidator(), Length(max=200)])
    niche = TextAreaField('Ниша', validators=[OptionalValidator()])
    benefit = TextAreaField('Польза для клиента', validators=[OptionalValidator()])
    about = TextAreaField('О себе', validators=[OptionalValidator()])
    email = StringField('Email', validators=[OptionalValidator(), Length(max=120)])
    phone = StringField('Телефон', validators=[OptionalValidator(), Length(max=60)])
    telegram = StringField('Telegram', validators=[OptionalValidator(), Length(max=120)])
    github = StringField('Ссылка на GitHub / портфолио', validators=[OptionalValidator(), Length(max=255)])
    avatar = FileField(
        'Аватар',
        validators=[OptionalValidator(), FileAllowed(IMAGE_EXTENSIONS, 'Только изображения!')],
    )
    submit = SubmitField('Сохранить')


class SpecializationForm(QuartForm):
    name = StringField('Название', validators=[DataRequired(), Length(max=120)])
    description = TextAreaField('Описание', validators=[OptionalValidator()])
    is_primary = BooleanField('Сделать основным навыком')
    submit = SubmitField('Сохранить')


class ServiceForm(QuartForm):
    name = StringField('Название', validators=[DataRequired(), Length(max=120)])
    description = TextAreaField('Описание', validators=[OptionalValidator()])
    submit = SubmitField('Сохранить')


class ProjectForm(QuartForm):
    title = StringField('Название', validators=[DataRequired(), Length(max=200)])
    description = TextAreaField('Описание', validators=[OptionalValidator()])
    repo_url = StringField(
        'Ссылка на репозиторий (GitHub / GitLab)',
        validators=[OptionalValidator(), URL(), Length(max=500)],
    )
    site_url = StringField(
        'Ссылка на работающий сайт',
        validators=[OptionalValidator(), URL(), Length(max=500)],
    )
    screenshots = MultipleFileField(
        'Скриншоты',
        validators=[OptionalValidator(), FileAllowed(IMAGE_EXTENSIONS, 'Только изображения!')],
    )
    submit = SubmitField('Сохранить')


class DeleteForm(QuartForm):
    """Пустая форма для защиты POST-запросов удаления CSRF-токеном."""

    submit = SubmitField('Удалить')


class ImportForm(QuartForm):
    """Форма загрузки JSON-файла с резервной копией данных."""

    data_file = FileField('Файл JSON')
    submit = SubmitField('Импортировать')


class ContactForm(QuartForm):
    """Форма обратной связи."""

    name = StringField('Ваше имя', validators=[DataRequired(), Length(max=120)])
    email = StringField('Email', validators=[DataRequired(), Email(), Length(max=120)])
    phone = StringField('Телефон', validators=[DataRequired(), Length(max=60)])
    subject = StringField('Заголовок', validators=[DataRequired(), Length(max=200)])
    body = TextAreaField('Сообщение', validators=[DataRequired()])
    submit = SubmitField('Отправить сообщение')
