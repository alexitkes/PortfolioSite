import json
import os
import uuid
from datetime import date, datetime, time, timedelta, timezone
from functools import wraps

from quart import (
    Blueprint,
    Response,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from sqlalchemy import or_
from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename

from backup import BackupError, export_data, import_data
from extensions import db
from forms import (
    DeleteForm,
    ImportForm,
    LoginForm,
    ProfileForm,
    ProjectForm,
    ServiceForm,
    SpecializationForm,
)
from models import (
    AssistantQuery,
    Message,
    Profile,
    Project,
    Screenshot,
    Service,
    Specialization,
    User,
)

admin_bp = Blueprint('admin', __name__)


# --------------------------------------------------------------------------- #
# Аутентификация (сессионная, без Flask-Login)
# --------------------------------------------------------------------------- #
def _get_current_user() -> User | None:
    user_id = session.get('user_id')
    if user_id is None:
        return None
    try:
        return db.session.get(User, int(user_id))
    except (TypeError, ValueError):
        return None


def login_required(view):
    """Ограничивает доступ к представлению после входа администратора."""

    @wraps(view)
    async def wrapped(*args, **kwargs):
        if _get_current_user() is None:
            await flash('Для доступа к админ-панели необходимо войти.', 'warning')
            next_url = request.full_path if request.query_string else request.path
            return redirect(url_for('admin.login', next=next_url))
        return await view(*args, **kwargs)

    return wrapped


# --------------------------------------------------------------------------- #
# Вспомогательные функции
# --------------------------------------------------------------------------- #
def _allowed_file(filename: str) -> bool:
    return (
        '.' in filename
        and filename.rsplit('.', 1)[1].lower() in current_app.config['ALLOWED_EXTENSIONS']
    )


async def _save_screenshot(file_storage) -> str:
    """Сохраняет загруженный файл под уникальным именем и возвращает его имя."""
    original = secure_filename(file_storage.filename or '')
    ext = original.rsplit('.', 1)[1].lower() if '.' in original else 'png'
    name = f'{uuid.uuid4().hex}.{ext}'
    await file_storage.save(os.path.join(current_app.config['UPLOAD_FOLDER'], name))
    return name


def _remove_screenshot_file(filename: str) -> None:
    path = os.path.join(current_app.config['UPLOAD_FOLDER'], filename)
    try:
        os.remove(path)
    except OSError:
        pass


async def _store_screenshots(project: Project, files) -> None:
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
            filename = await _save_screenshot(storage)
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
async def login():
    if _get_current_user() is not None:
        return redirect(url_for('admin.dashboard'))

    form = await LoginForm.create_form()
    if form.validate_on_submit():
        user = User.query.filter_by(username=form.username.data.strip()).first()
        if user and user.check_password(form.password.data):
            session['user_id'] = user.id
            session.permanent = True
            await flash('Вы вошли в админ-панель.', 'success')
            next_url = request.args.get('next')
            return redirect(next_url or url_for('admin.dashboard'))
        await flash('Неверный логин или пароль.', 'danger')
    return await render_template('admin/login.html', form=form)


@admin_bp.route('/logout')
@login_required
async def logout():
    session.pop('user_id', None)
    await flash('Вы вышли из админ-панели.', 'info')
    return redirect(url_for('main.index'))


# --------------------------------------------------------------------------- #
# Дашборд
# --------------------------------------------------------------------------- #
@admin_bp.route('/')
@login_required
async def dashboard():
    stats = {
        'specializations': Specialization.query.count(),
        'services': Service.query.count(),
        'projects': Project.query.count(),
        'screenshots': Screenshot.query.count(),
        'unread_messages': Message.query.filter_by(is_read=False).count(),
    }
    import_form = await ImportForm.create_form()
    return await render_template(
        'admin/dashboard.html', stats=stats, import_form=import_form
    )


# --------------------------------------------------------------------------- #
# Экспорт и импорт данных в JSON
# --------------------------------------------------------------------------- #
@admin_bp.route('/export')
@login_required
async def export_json():
    """Отдаёт резервную копию данных сайта в виде JSON-файла."""
    payload = export_data(current_app.config['UPLOAD_FOLDER'])
    content = json.dumps(payload, ensure_ascii=False, indent=2)
    timestamp = datetime.utcnow().strftime('%Y%m%d-%H%M%S')
    response = Response(content, mimetype='application/json')
    response.headers['Content-Disposition'] = (
        f'attachment; filename="portfolio-backup-{timestamp}.json"'
    )
    return response


@admin_bp.route('/import', methods=['POST'])
@login_required
async def import_json():
    """Полностью заменяет данные сайта содержимым загруженного JSON-файла."""
    current_user = _get_current_user()
    current_username = current_user.username if current_user is not None else None

    form = await ImportForm.create_form()
    if not form.validate_on_submit():
        await flash('Не удалось обработать форму импорта.', 'danger')
        return redirect(url_for('admin.dashboard'))

    upload = form.data_file.data
    if not isinstance(upload, FileStorage) or not upload.filename:
        await flash('Выберите JSON-файл для импорта.', 'danger')
        return redirect(url_for('admin.dashboard'))

    try:
        raw = upload.stream.read()
        payload = json.loads(raw.decode('utf-8-sig'))
    except (UnicodeDecodeError, json.JSONDecodeError):
        await flash('Файл не является корректным JSON.', 'danger')
        return redirect(url_for('admin.dashboard'))

    try:
        stats = import_data(payload, current_app.config['UPLOAD_FOLDER'])
    except BackupError as error:
        db.session.rollback()
        await flash(f'Ошибка импорта: {error}', 'danger')
        return redirect(url_for('admin.dashboard'))
    except Exception:  # noqa: BLE001
        db.session.rollback()
        current_app.logger.exception('Ошибка при импорте данных из JSON')
        await flash('Не удалось импортировать данные из файла.', 'danger')
        return redirect(url_for('admin.dashboard'))

    if current_username:
        imported_user = User.query.filter_by(username=current_username).first()
        if imported_user is not None:
            session['user_id'] = imported_user.id
            session.permanent = True
            await flash(
                'Импорт выполнен: '
                f'услуг — {stats["services"]}, навыков — {stats["specializations"]}, '
                f'проектов — {stats["projects"]}, скриншотов — {stats["screenshots"]}.',
                'success',
            )
            return redirect(url_for('admin.dashboard'))

    session.pop('user_id', None)
    await flash(
        'Данные импортированы. Войдите в админ-панель заново.',
        'warning',
    )
    return redirect(url_for('admin.login'))


# --------------------------------------------------------------------------- #
# Редактирование данных главной страницы (профиль)
# --------------------------------------------------------------------------- #
@admin_bp.route('/profile', methods=['GET', 'POST'])
@login_required
async def profile():
    profile_obj = Profile.get_solo()
    form = await ProfileForm.create_form()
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
                profile_obj.avatar = await _save_screenshot(avatar)
            else:
                await flash('Аватар: допустимы только изображения.', 'danger')

        db.session.commit()
        await flash('Данные главной страницы сохранены.', 'success')
        return redirect(url_for('admin.profile'))
    return await render_template('admin/profile.html', form=form)


# --------------------------------------------------------------------------- #
# Специализации
# --------------------------------------------------------------------------- #
@admin_bp.route('/specializations')
@login_required
async def specializations():
    items = (
        Specialization.query
        .order_by(Specialization.is_primary.desc(), Specialization.position, Specialization.id)
        .all()
    )
    return await render_template(
        'admin/specializations.html',
        items=items,
        delete_form=await DeleteForm.create_form(),
    )


@admin_bp.route('/specializations/new', methods=['GET', 'POST'])
@login_required
async def specialization_new():
    form = await SpecializationForm.create_form()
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
        await flash('Навык добавлен.', 'success')
        return redirect(url_for('admin.specializations'))
    return await render_template('admin/specialization_form.html', form=form, spec=None)


@admin_bp.route('/specializations/<int:spec_id>/edit', methods=['GET', 'POST'])
@login_required
async def specialization_edit(spec_id):
    spec = Specialization.query.get_or_404(spec_id)
    form = await SpecializationForm.create_form(obj=spec)
    if form.validate_on_submit():
        spec.name = form.name.data.strip()
        spec.description = form.description.data or ''
        spec.is_primary = form.is_primary.data
        if spec.is_primary:
            _clear_primary(except_id=spec.id)
        db.session.commit()
        _ensure_primary()
        await flash('Навык обновлён.', 'success')
        return redirect(url_for('admin.specializations'))
    return await render_template('admin/specialization_form.html', form=form, spec=spec)


@admin_bp.route('/specializations/<int:spec_id>/delete', methods=['POST'])
@login_required
async def specialization_delete(spec_id):
    form = await DeleteForm.create_form()
    if form.validate_on_submit():
        spec = Specialization.query.get_or_404(spec_id)
        db.session.delete(spec)
        db.session.commit()
        _ensure_primary()
        await flash('Навык удалён.', 'success')
    else:
        await flash('Не удалось удалить навык.', 'danger')
    return redirect(url_for('admin.specializations'))


# --------------------------------------------------------------------------- #
# Услуги
# --------------------------------------------------------------------------- #
@admin_bp.route('/services')
@login_required
async def services():
    items = Service.query.order_by(Service.position, Service.id).all()
    return await render_template(
        'admin/services.html',
        items=items,
        delete_form=await DeleteForm.create_form(),
    )


@admin_bp.route('/services/new', methods=['GET', 'POST'])
@login_required
async def service_new():
    form = await ServiceForm.create_form()
    if form.validate_on_submit():
        service = Service(
            name=form.name.data.strip(),
            description=form.description.data or '',
        )
        db.session.add(service)
        db.session.commit()
        await flash('Услуга добавлена.', 'success')
        return redirect(url_for('admin.services'))
    return await render_template('admin/service_form.html', form=form, service=None)


@admin_bp.route('/services/<int:service_id>/edit', methods=['GET', 'POST'])
@login_required
async def service_edit(service_id):
    service = Service.query.get_or_404(service_id)
    form = await ServiceForm.create_form(obj=service)
    if form.validate_on_submit():
        service.name = form.name.data.strip()
        service.description = form.description.data or ''
        db.session.commit()
        await flash('Услуга обновлена.', 'success')
        return redirect(url_for('admin.services'))
    return await render_template('admin/service_form.html', form=form, service=service)


@admin_bp.route('/services/<int:service_id>/delete', methods=['POST'])
@login_required
async def service_delete(service_id):
    form = await DeleteForm.create_form()
    if form.validate_on_submit():
        service = Service.query.get_or_404(service_id)
        db.session.delete(service)
        db.session.commit()
        await flash('Услуга удалена.', 'success')
    else:
        await flash('Не удалось удалить услугу.', 'danger')
    return redirect(url_for('admin.services'))


# --------------------------------------------------------------------------- #
# Проекты
# --------------------------------------------------------------------------- #
@admin_bp.route('/projects')
@login_required
async def projects():
    items = (
        Project.query
        .order_by(Project.position, Project.created_at.desc())
        .all()
    )
    return await render_template(
        'admin/projects.html',
        items=items,
        delete_form=await DeleteForm.create_form(),
    )


@admin_bp.route('/projects/new', methods=['GET', 'POST'])
@login_required
async def project_new():
    form = await ProjectForm.create_form()
    if form.validate_on_submit():
        project = Project(
            title=form.title.data.strip(),
            description=form.description.data or '',
            repo_url=(form.repo_url.data or '').strip(),
            site_url=(form.site_url.data or '').strip(),
        )
        db.session.add(project)
        db.session.flush()  # получаем project.id до сохранения скриншотов
        await _store_screenshots(project, form.screenshots.data)
        db.session.commit()
        await flash('Проект добавлен.', 'success')
        return redirect(url_for('admin.projects'))
    return await render_template('admin/project_form.html', form=form, project=None)


@admin_bp.route('/projects/<int:project_id>/edit', methods=['GET', 'POST'])
@login_required
async def project_edit(project_id):
    project = Project.query.get_or_404(project_id)
    form = await ProjectForm.create_form()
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
        await _store_screenshots(project, form.screenshots.data)
        db.session.commit()
        await flash('Проект обновлён.', 'success')
        return redirect(url_for('admin.projects'))
    return await render_template('admin/project_form.html', form=form, project=project)


@admin_bp.route('/projects/<int:project_id>/delete', methods=['POST'])
@login_required
async def project_delete(project_id):
    form = await DeleteForm.create_form()
    if form.validate_on_submit():
        project = Project.query.get_or_404(project_id)
        for shot in project.screenshots:
            _remove_screenshot_file(shot.filename)
        db.session.delete(project)
        db.session.commit()
        await flash('Проект удалён.', 'success')
    else:
        await flash('Не удалось удалить проект.', 'danger')
    return redirect(url_for('admin.projects'))


@admin_bp.route('/screenshots/<int:shot_id>/delete', methods=['POST'])
@login_required
async def screenshot_delete(shot_id):
    form = await DeleteForm.create_form()
    shot = Screenshot.query.get_or_404(shot_id)
    project_id = shot.project_id
    if form.validate_on_submit():
        _remove_screenshot_file(shot.filename)
        db.session.delete(shot)
        db.session.commit()
        await flash('Скриншот удалён.', 'success')
    else:
        await flash('Не удалось удалить скриншот.', 'danger')
    return redirect(url_for('admin.project_edit', project_id=project_id))


# --------------------------------------------------------------------------- #
# Логи обращений к чат-боту
# --------------------------------------------------------------------------- #
def _parse_date_boundary(raw: str, end: bool) -> datetime | None:
    """Преобразует значение фильтра даты в границу для сравнения с created_at."""
    raw = (raw or '').strip()
    if not raw:
        return None
    try:
        parsed_date = date.fromisoformat(raw)
    except ValueError:
        try:
            parsed_dt = datetime.fromisoformat(raw.replace('Z', '+00:00'))
        except ValueError:
            return None
        if parsed_dt.tzinfo is not None:
            parsed_dt = parsed_dt.astimezone(timezone.utc).replace(tzinfo=None)
        if end:
            parsed_dt += timedelta(microseconds=1)
        return parsed_dt
    if end:
        return datetime.combine(parsed_date + timedelta(days=1), time.min)
    return datetime.combine(parsed_date, time.min)


def _escape_like(value: str) -> str:
    return value.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')


@admin_bp.route('/assistant-logs')
@login_required
async def assistant_logs():
    """Журнал обращений к чат-боту с фильтрацией и поиском."""
    start_raw = (
        request.args.get('start_date')
        or request.args.get('date_from')
        or ''
    )
    end_raw = (
        request.args.get('end_date')
        or request.args.get('date_to')
        or ''
    )
    ip_address = (request.args.get('ip') or request.args.get('ip_address') or '').strip()
    status = (request.args.get('status') or '').strip()
    if status not in (AssistantQuery.STATUS_SUCCESS, AssistantQuery.STATUS_ERROR):
        status = ''
    search = (request.args.get('q') or request.args.get('search') or '').strip()

    query = AssistantQuery.query

    start_dt = _parse_date_boundary(start_raw, end=False)
    if start_dt is not None:
        query = query.filter(AssistantQuery.created_at >= start_dt)

    end_dt = _parse_date_boundary(end_raw, end=True)
    if end_dt is not None:
        query = query.filter(AssistantQuery.created_at < end_dt)

    if ip_address:
        query = query.filter(
            AssistantQuery.ip_address.ilike(
                f'%{_escape_like(ip_address)}%', escape='\\'
            )
        )

    if status:
        query = query.filter(AssistantQuery.status == status)

    for word in search.split():
        pattern = f'%{_escape_like(word)}%'
        query = query.filter(
            or_(
                AssistantQuery.question.ilike(pattern, escape='\\'),
                AssistantQuery.answer.ilike(pattern, escape='\\'),
            )
        )

    items = (
        query
        .order_by(AssistantQuery.created_at.desc(), AssistantQuery.id.desc())
        .all()
    )

    return await render_template(
        'admin/assistant_logs.html',
        items=items,
        start_date=start_raw.strip(),
        end_date=end_raw.strip(),
        ip_address=ip_address,
        status=status,
        search=search,
        total_count=len(items),
    )


# --------------------------------------------------------------------------- #
# Сообщения обратной связи
# --------------------------------------------------------------------------- #
@admin_bp.route('/messages')
@login_required
async def messages():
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
    return await render_template(
        'admin/messages.html',
        items=items,
        status=status,
        unread_count=Message.query.filter_by(is_read=False).count(),
        read_count=Message.query.filter_by(is_read=True).count(),
        delete_form=await DeleteForm.create_form(),
    )


@admin_bp.route('/messages/<int:message_id>')
@login_required
async def message_detail(message_id):
    """Просмотр сообщения. При открытии помечается как просмотренное."""
    message = Message.query.get_or_404(message_id)
    if not message.is_read:
        message.is_read = True
        message.read_at = datetime.utcnow()
        db.session.commit()
    return await render_template(
        'admin/message_detail.html',
        message=message,
        delete_form=await DeleteForm.create_form(),
    )


@admin_bp.route('/messages/<int:message_id>/toggle', methods=['POST'])
@login_required
async def message_toggle(message_id):
    """Переключает статус «просмотрено/не просмотрено»."""
    form = await DeleteForm.create_form()
    if form.validate_on_submit():
        message = Message.query.get_or_404(message_id)
        message.is_read = not message.is_read
        message.read_at = datetime.utcnow() if message.is_read else None
        db.session.commit()
        await flash('Статус сообщения обновлён.', 'success')
    else:
        await flash('Не удалось изменить статус сообщения.', 'danger')
    return redirect(request.referrer or url_for('admin.messages'))


@admin_bp.route('/messages/<int:message_id>/delete', methods=['POST'])
@login_required
async def message_delete(message_id):
    """Удаляет сообщение."""
    form = await DeleteForm.create_form()
    if form.validate_on_submit():
        message = Message.query.get_or_404(message_id)
        db.session.delete(message)
        db.session.commit()
        await flash('Сообщение удалено.', 'success')
    else:
        await flash('Не удалось удалить сообщение.', 'danger')
    return redirect(url_for('admin.messages', status=request.args.get('status', 'unread')))
