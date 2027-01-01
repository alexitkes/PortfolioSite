from flask_wtf import FlaskForm
from flask_wtf.file import FileAllowed, FileField, MultipleFileField
from wtforms import (
    BooleanField,
    PasswordField,
    StringField,
    SubmitField,
    TextAreaField,
)
from wtforms.validators import DataRequired, Email, Length, Optional, URL


IMAGE_EXTENSIONS = ['png', 'jpg', 'jpeg', 'gif', 'webp', 'bmp']


class LoginForm(FlaskForm):
    username = StringField('Логин', validators=[DataRequired(), Length(max=64)])
    password = PasswordField('Пароль', validators=[DataRequired()])
    submit = SubmitField('Войти')


class ProfileForm(FlaskForm):
    full_name = StringField('Имя', validators=[Optional(), Length(max=120)])
    headline = StringField('Короткий заголовок', validators=[Optional(), Length(max=200)])
    niche = TextAreaField('Ниша', validators=[Optional()])
    benefit = TextAreaField('Польза для клиента', validators=[Optional()])
    about = TextAreaField('О себе', validators=[Optional()])
    email = StringField('Email', validators=[Optional(), Length(max=120)])
    phone = StringField('Телефон', validators=[Optional(), Length(max=60)])
    telegram = StringField('Telegram', validators=[Optional(), Length(max=120)])
    github = StringField('Ссылка на GitHub / портфолио', validators=[Optional(), Length(max=255)])
    avatar = FileField(
        'Аватар',
        validators=[Optional(), FileAllowed(IMAGE_EXTENSIONS, 'Только изображения!')],
    )
    submit = SubmitField('Сохранить')


class SpecializationForm(FlaskForm):
    name = StringField('Название', validators=[DataRequired(), Length(max=120)])
    description = TextAreaField('Описание', validators=[Optional()])
    is_primary = BooleanField('Сделать основным навыком')
    submit = SubmitField('Сохранить')


class ServiceForm(FlaskForm):
    name = StringField('Название', validators=[DataRequired(), Length(max=120)])
    description = TextAreaField('Описание', validators=[Optional()])
    submit = SubmitField('Сохранить')


class ProjectForm(FlaskForm):
    title = StringField('Название', validators=[DataRequired(), Length(max=200)])
    description = TextAreaField('Описание', validators=[Optional()])
    repo_url = StringField(
        'Ссылка на репозиторий (GitHub / GitLab)',
        validators=[Optional(), URL(), Length(max=500)],
    )
    site_url = StringField(
        'Ссылка на работающий сайт',
        validators=[Optional(), URL(), Length(max=500)],
    )
    screenshots = MultipleFileField(
        'Скриншоты',
        validators=[Optional(), FileAllowed(IMAGE_EXTENSIONS, 'Только изображения!')],
    )
    submit = SubmitField('Сохранить')


class DeleteForm(FlaskForm):
    """Пустая форма для защиты POST-запросов удаления CSRF-токеном."""

    submit = SubmitField('Удалить')


class ContactForm(FlaskForm):
    """Форма обратной связи."""

    name = StringField('Ваше имя', validators=[DataRequired(), Length(max=120)])
    email = StringField('Email', validators=[DataRequired(), Email(), Length(max=120)])
    phone = StringField('Телефон', validators=[DataRequired(), Length(max=60)])
    subject = StringField('Заголовок', validators=[DataRequired(), Length(max=200)])
    body = TextAreaField('Сообщение', validators=[DataRequired()])
    submit = SubmitField('Отправить сообщение')
