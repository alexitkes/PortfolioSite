import os
import uuid
from datetime import datetime

from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required, login_user, logout_user
from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename

from extensions import db
from forms import (
    DeleteForm,
    LoginForm,
    ProfileForm,
    ProjectForm,
    ServiceForm,
    SpecializationForm,
)
from models import Message, Profile, Project, Screenshot, Service, Specialization, User

admin_bp = Blueprint('admin', __name__)


# --------------------------------------------------------------------------- #
# Вспомогательные функции
# --------------------------------------------------------------------------- #
def _allowed_file(filename: str) -> bool:
    return (
        '.' in filename
        and filename.rsplit('.', 1)[1].lower() in current_app.config['ALLOWED_EXTENSIONS']
    )


def _save_screenshot(file_storage) -> str:
    """Сохраняет загруженный файл под уникальным именем и возвращает его имя."""
    original = secure_filename(file_storage.filename or '')
    ext = original.rsplit('.', 1)[1].lower() if '.' in original else 'png'
    name = f'{uuid.uuid4().hex}.{ext}'
    file_storage.save(os.path.join(current_app.config['UPLOAD_FOLDER'], name))
    return name


def _remove_screenshot_file(filename: str) -> None:
    path = os.path.join(current_app.config['UPLOAD_FOLDER'], filename)
    try:
        os.remove(path)
    except OSError:
        pass


def _store_screenshots(project: Project, files) -> None:
    """Добавляет загруженные скриншоты к проекту.

    Обрабатываются только реальные загруженные файлы (``FileStorage``), чтобы
    привязка формы к объекту не приводила к попытке сохранить уже
    существующие записи ``Screenshot``.
    """
    position = len(project.screenshots)
    for storage in files or []:
        if (
            isinstance(storage, FileStorage)
            and storage.filename
            and _allowed_file(storage.filename)
        ):
            filename = _save_screenshot(storage)
            project.screenshots.append(Screenshot(filename=filename, position=position))
            position += 1


def _clear_primary(except_id: int | None = None) -> None:
    """Снимает флаг основной специализации со всех записей (кроме except_id)."""
    query = Specialization.query.filter_by(is_primary=True)
    if except_id is not None:
        query = query.filter(Specialization.id != except_id)
    for spec in query.all():
        spec.is_primary = False


def _ensure_primary() -> None:
    """Гарантирует, что существует хотя бы одна основная специализация."""
    if Specialization.query.filter_by(is_primary=True).first() is None:
        first = (
            Specialization.query
            .order_by(Specialization.position, Specialization.id)
            .first()
        )
        if first is not None:
            first.is_primary = True
            db.session.commit()


# --------------------------------------------------------------------------- #
# Аутентификация
# --------------------------------------------------------------------------- #
@admin_bp.route('/login', methods=['GET', 'POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('admin.dashboard'))

    form = LoginForm()
    if form.validate_on_submit():
        user = User.query.filter_by(username=form.username.data.strip()).first()
        if user and user.check_password(form.password.data):
            login_user(user, remember=True)
            flash('Вы вошли в админ-панель.', 'success')
            next_url = request.args.get('next')
            return redirect(next_url or url_for('admin.dashboard'))
        flash('Неверный логин или пароль.', 'danger')
    return render_template('admin/login.html', form=form)


@admin_bp.route('/logout')
@login_required
def logout():
    logout_user()
    flash('Вы вышли из админ-панели.', 'info')
    return redirect(url_for('main.index'))


# --------------------------------------------------------------------------- #
# Дашборд
# --------------------------------------------------------------------------- #
@admin_bp.route('/')
@login_required
def dashboard():
    stats = {
        'specializations': Specialization.query.count(),
        'services': Service.query.count(),
        'projects': Project.query.count(),
        'screenshots': Screenshot.query.count(),
        'unread_messages': Message.query.filter_by(is_read=False).count(),
    }
    return render_template('admin/dashboard.html', stats=stats)


# --------------------------------------------------------------------------- #
# Редактирование данных главной страницы (профиль)
# --------------------------------------------------------------------------- #
@admin_bp.route('/profile', methods=['GET', 'POST'])
@login_required
def profile():
    profile_obj = Profile.get_solo()
    form = ProfileForm()
    # Не привязываем форму к объекту целиком: иначе имя файла аватара
    # попадёт в поле загрузки. Текстовые поля заполняем вручную.
    if not form.is_submitted():
        form.full_name.data = profile_obj.full_name
        form.headline.data = profile_obj.headline
        form.niche.data = profile_obj.niche
        form.benefit.data = profile_obj.benefit
        form.about.data = profile_obj.about
        form.email.data = profile_obj.email
        form.phone.data = profile_obj.phone
        form.telegram.data = profile_obj.telegram
        form.github.data = profile_obj.github

    if form.validate_on_submit():
        profile_obj.full_name = form.full_name.data or ''
        profile_obj.headline = form.headline.data or ''
        profile_obj.niche = form.niche.data or ''
        profile_obj.benefit = form.benefit.data or ''
        profile_obj.about = form.about.data or ''
        profile_obj.email = form.email.data or ''
        profile_obj.phone = form.phone.data or ''
        profile_obj.telegram = form.telegram.data or ''
        profile_obj.github = form.github.data or ''

        avatar = form.avatar.data
        if isinstance(avatar, FileStorage) and avatar.filename:
            if _allowed_file(avatar.filename):
                if profile_obj.avatar:
                    _remove_screenshot_file(profile_obj.avatar)
                profile_obj.avatar = _save_screenshot(avatar)
            else:
                flash('Аватар: допустимы только изображения.', 'danger')

        db.session.commit()
        flash('Данные главной страницы сохранены.', 'success')
        return redirect(url_for('admin.profile'))
    return render_template('admin/profile.html', form=form)


# --------------------------------------------------------------------------- #
# Специализации
# --------------------------------------------------------------------------- #
@admin_bp.route('/specializations')
@login_required
def specializations():
    items = (
        Specialization.query
        .order_by(Specialization.is_primary.desc(), Specialization.position, Specialization.id)
        .all()
    )
    return render_template(
        'admin/specializations.html',
        items=items,
        delete_form=DeleteForm(),
    )


@admin_bp.route('/specializations/new', methods=['GET', 'POST'])
@login_required
def specialization_new():
    form = SpecializationForm()
    if form.validate_on_submit():
        spec = Specialization(
            name=form.name.data.strip(),
            description=form.description.data or '',
            is_primary=form.is_primary.data,
        )
        if spec.is_primary:
            _clear_primary()
        db.session.add(spec)
        db.session.commit()
        _ensure_primary()
        flash('Навык добавлен.', 'success')
        return redirect(url_for('admin.specializations'))
    return render_template('admin/specialization_form.html', form=form, spec=None)


@admin_bp.route('/specializations/<int:spec_id>/edit', methods=['GET', 'POST'])
@login_required
def specialization_edit(spec_id):
    spec = Specialization.query.get_or_404(spec_id)
    form = SpecializationForm(obj=spec)
    if form.validate_on_submit():
        spec.name = form.name.data.strip()
        spec.description = form.description.data or ''
        spec.is_primary = form.is_primary.data
        if spec.is_primary:
            _clear_primary(except_id=spec.id)
        db.session.commit()
        _ensure_primary()
        flash('Навык обновлён.', 'success')
        return redirect(url_for('admin.specializations'))
    return render_template('admin/specialization_form.html', form=form, spec=spec)


@admin_bp.route('/specializations/<int:spec_id>/delete', methods=['POST'])
@login_required
def specialization_delete(spec_id):
    form = DeleteForm()
    if form.validate_on_submit():
        spec = Specialization.query.get_or_404(spec_id)
        db.session.delete(spec)
        db.session.commit()
        _ensure_primary()
        flash('Навык удалён.', 'success')
    else:
        flash('Не удалось удалить навык.', 'danger')
    return redirect(url_for('admin.specializations'))


# --------------------------------------------------------------------------- #
# Услуги
# --------------------------------------------------------------------------- #
@admin_bp.route('/services')
@login_required
def services():
    items = Service.query.order_by(Service.position, Service.id).all()
    return render_template(
        'admin/services.html',
        items=items,
        delete_form=DeleteForm(),
    )


@admin_bp.route('/services/new', methods=['GET', 'POST'])
@login_required
def service_new():
    form = ServiceForm()
    if form.validate_on_submit():
        service = Service(
            name=form.name.data.strip(),
            description=form.description.data or '',
        )
        db.session.add(service)
        db.session.commit()
        flash('Услуга добавлена.', 'success')
        return redirect(url_for('admin.services'))
    return render_template('admin/service_form.html', form=form, service=None)


@admin_bp.route('/services/<int:service_id>/edit', methods=['GET', 'POST'])
@login_required
def service_edit(service_id):
    service = Service.query.get_or_404(service_id)
    form = ServiceForm(obj=service)
    if form.validate_on_submit():
        service.name = form.name.data.strip()
        service.description = form.description.data or ''
        db.session.commit()
        flash('Услуга обновлена.', 'success')
        return redirect(url_for('admin.services'))
    return render_template('admin/service_form.html', form=form, service=service)


@admin_bp.route('/services/<int:service_id>/delete', methods=['POST'])
@login_required
def service_delete(service_id):
    form = DeleteForm()
    if form.validate_on_submit():
        service = Service.query.get_or_404(service_id)
        db.session.delete(service)
        db.session.commit()
        flash('Услуга удалена.', 'success')
    else:
        flash('Не удалось удалить услугу.', 'danger')
    return redirect(url_for('admin.services'))


# --------------------------------------------------------------------------- #
# Проекты
# --------------------------------------------------------------------------- #
@admin_bp.route('/projects')
@login_required
def projects():
    items = (
        Project.query
        .order_by(Project.position, Project.created_at.desc())
        .all()
    )
    return render_template(
        'admin/projects.html',
        items=items,
        delete_form=DeleteForm(),
    )


@admin_bp.route('/projects/new', methods=['GET', 'POST'])
@login_required
def project_new():
    form = ProjectForm()
    if form.validate_on_submit():
        project = Project(
            title=form.title.data.strip(),
            description=form.description.data or '',
            repo_url=(form.repo_url.data or '').strip(),
            site_url=(form.site_url.data or '').strip(),
        )
        db.session.add(project)
        db.session.flush()  # получаем project.id до сохранения скриншотов
        _store_screenshots(project, form.screenshots.data)
        db.session.commit()
        flash('Проект добавлен.', 'success')
        return redirect(url_for('admin.projects'))
    return render_template('admin/project_form.html', form=form, project=None)


@admin_bp.route('/projects/<int:project_id>/edit', methods=['GET', 'POST'])
@login_required
def project_edit(project_id):
    project = Project.query.get_or_404(project_id)
    form = ProjectForm()
    # Не привязываем форму к объекту целиком: иначе список существующих
    # скриншотов попадёт в поле загрузки файлов. Заполняем поля вручную.
    if not form.is_submitted():
        form.title.data = project.title
        form.description.data = project.description
        form.repo_url.data = project.repo_url
        form.site_url.data = project.site_url
    if form.validate_on_submit():
        project.title = form.title.data.strip()
        project.description = form.description.data or ''
        project.repo_url = (form.repo_url.data or '').strip()
        project.site_url = (form.site_url.data or '').strip()
        _store_screenshots(project, form.screenshots.data)
        db.session.commit()
        flash('Проект обновлён.', 'success')
        return redirect(url_for('admin.projects'))
    return render_template('admin/project_form.html', form=form, project=project)


@admin_bp.route('/projects/<int:project_id>/delete', methods=['POST'])
@login_required
def project_delete(project_id):
    form = DeleteForm()
    if form.validate_on_submit():
        project = Project.query.get_or_404(project_id)
        for shot in project.screenshots:
            _remove_screenshot_file(shot.filename)
        db.session.delete(project)
        db.session.commit()
        flash('Проект удалён.', 'success')
    else:
        flash('Не удалось удалить проект.', 'danger')
    return redirect(url_for('admin.projects'))


@admin_bp.route('/screenshots/<int:shot_id>/delete', methods=['POST'])
@login_required
def screenshot_delete(shot_id):
    form = DeleteForm()
    shot = Screenshot.query.get_or_404(shot_id)
    project_id = shot.project_id
    if form.validate_on_submit():
        _remove_screenshot_file(shot.filename)
        db.session.delete(shot)
        db.session.commit()
        flash('Скриншот удалён.', 'success')
    else:
        flash('Не удалось удалить скриншот.', 'danger')
    return redirect(url_for('admin.project_edit', project_id=project_id))


# --------------------------------------------------------------------------- #
# Сообщения обратной связи
# --------------------------------------------------------------------------- #
@admin_bp.route('/messages')
@login_required
def messages():
    """Список сообщений: непросмотренные или просмотренные."""
    status = request.args.get('status', 'unread')
    if status not in ('unread', 'read'):
        status = 'unread'

    query = Message.query
    if status == 'read':
        query = query.filter_by(is_read=True)
    else:
        query = query.filter_by(is_read=False)

    items = query.order_by(Message.created_at.desc()).all()
    return render_template(
        'admin/messages.html',
        items=items,
        status=status,
        unread_count=Message.query.filter_by(is_read=False).count(),
        read_count=Message.query.filter_by(is_read=True).count(),
        delete_form=DeleteForm(),
    )


@admin_bp.route('/messages/<int:message_id>')
@login_required
def message_detail(message_id):
    """Просмотр сообщения. При открытии помечается как просмотренное."""
    message = Message.query.get_or_404(message_id)
    if not message.is_read:
        message.is_read = True
        message.read_at = datetime.utcnow()
        db.session.commit()
    return render_template(
        'admin/message_detail.html',
        message=message,
        delete_form=DeleteForm(),
    )


@admin_bp.route('/messages/<int:message_id>/toggle', methods=['POST'])
@login_required
def message_toggle(message_id):
    """Переключает статус «просмотрено/не просмотрено»."""
    form = DeleteForm()
    if form.validate_on_submit():
        message = Message.query.get_or_404(message_id)
        message.is_read = not message.is_read
        message.read_at = datetime.utcnow() if message.is_read else None
        db.session.commit()
        flash('Статус сообщения обновлён.', 'success')
    else:
        flash('Не удалось изменить статус сообщения.', 'danger')
    return redirect(request.referrer or url_for('admin.messages'))


@admin_bp.route('/messages/<int:message_id>/delete', methods=['POST'])
@login_required
def message_delete(message_id):
    """Удаляет сообщение."""
    form = DeleteForm()
    if form.validate_on_submit():
        message = Message.query.get_or_404(message_id)
        db.session.delete(message)
        db.session.commit()
        flash('Сообщение удалено.', 'success')
    else:
        flash('Не удалось удалить сообщение.', 'danger')
    return redirect(url_for('admin.messages', status=request.args.get('status', 'unread')))
