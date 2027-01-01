from quart import (
    Blueprint,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    send_from_directory,
    url_for,
)

from extensions import db
from forms import ContactForm
from models import Message, Profile, Project, Service, Specialization

main_bp = Blueprint('main', __name__)


@main_bp.route('/')
async def index():
    """Главная страница: личный бренд, специализации и проекты."""
    profile = Profile.get_solo()
    specializations = (
        Specialization.query
        .order_by(Specialization.is_primary.desc(), Specialization.position, Specialization.id)
        .all()
    )
    services = (
        Service.query
        .order_by(Service.position, Service.id)
        .all()
    )
    projects = (
        Project.query
        .order_by(Project.position, Project.created_at.desc())
        .all()
    )
    return await render_template(
        'index.html',
        profile=profile,
        specializations=specializations,
        services=services,
        projects=projects,
    )


@main_bp.route('/projects/<int:project_id>')
async def project_detail(project_id):
    """Страница отдельного проекта со всеми скриншотами."""
    project = Project.query.get_or_404(project_id)
    return await render_template('project_detail.html', project=project)


@main_bp.route('/media/<path:filename>')
async def media(filename):
    """Отдаёт загруженные медиафайлы (скриншоты) из папки media/."""
    return await send_from_directory(current_app.config['MEDIA_FOLDER'], filename)


@main_bp.route('/contact', methods=['GET', 'POST'])
async def contact():
    """Страница обратной связи: форма отправки сообщения."""
    form = await ContactForm.create_form()
    if form.validate_on_submit():
        message = Message(
            name=form.name.data.strip(),
            email=form.email.data.strip(),
            phone=form.phone.data.strip(),
            subject=form.subject.data.strip(),
            body=form.body.data.strip(),
        )
        db.session.add(message)
        db.session.commit()
        await flash('Спасибо! Ваше сообщение отправлено. Я свяжусь с вами.', 'success')
        return redirect(url_for('main.contact'))
    return await render_template('contact.html', form=form)


@main_bp.app_errorhandler(404)
async def not_found(error):
    return await render_template('404.html'), 404


@main_bp.app_errorhandler(413)
async def too_large(error):
    abort(413, 'Файл слишком большой. Максимальный размер загрузки — 16 МБ.')
