"""Экспорт и импорт данных сайта в формат JSON.

В резервную копию попадают данные главной страницы (профиль с аватаром),
пользователи админ-панели, услуги, навыки и проекты со скриншотами.
Изображения кодируются в base64. Сообщения обратной связи и история
диалогов чат-бота в резервную копию не включаются.
"""

from __future__ import annotations

import base64
import binascii
import os
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from werkzeug.security import generate_password_hash
from werkzeug.utils import secure_filename

from extensions import db
from models import (
    AssistantQuery,
    ChatMessage,
    Message,
    Profile,
    Project,
    Screenshot,
    Service,
    Specialization,
    User,
)

BACKUP_VERSION = 1


class BackupError(ValueError):
    """Ошибка чтения или проверки файла резервной копии."""


def _read_file_base64(upload_folder: str, filename: str) -> Optional[Dict[str, str]]:
    if not filename:
        return None
    safe_name = os.path.basename(filename)
    path = os.path.join(upload_folder, safe_name)
    if not os.path.isfile(path):
        return None
    with open(path, 'rb') as file:
        content = file.read()
    return {
        'filename': safe_name,
        'content_base64': base64.b64encode(content).decode('ascii'),
    }


def export_data(upload_folder: str) -> Dict[str, Any]:
    """Собирает все сохраняемые данные приложения в словарь для JSON."""
    profile = Profile.query.first()
    profile_data: Dict[str, Any] = {
        'full_name': '',
        'headline': '',
        'niche': '',
        'benefit': '',
        'about': '',
        'email': '',
        'phone': '',
        'telegram': '',
        'github': '',
        'avatar': None,
    }
    if profile is not None:
        profile_data.update({
            'full_name': profile.full_name or '',
            'headline': profile.headline or '',
            'niche': profile.niche or '',
            'benefit': profile.benefit or '',
            'about': profile.about or '',
            'email': profile.email or '',
            'phone': profile.phone or '',
            'telegram': profile.telegram or '',
            'github': profile.github or '',
            'avatar': _read_file_base64(upload_folder, profile.avatar or ''),
        })

    users = User.query.order_by(User.id).all()
    specializations = (
        Specialization.query
        .order_by(Specialization.is_primary.desc(), Specialization.position, Specialization.id)
        .all()
    )
    services = Service.query.order_by(Service.position, Service.id).all()
    projects = (
        Project.query
        .order_by(Project.position, Project.created_at.desc(), Project.id)
        .all()
    )

    projects_data: List[Dict[str, Any]] = []
    for project in projects:
        screenshots_data: List[Dict[str, Any]] = []
        for shot in sorted(project.screenshots, key=lambda item: (item.position, item.id)):
            file_info = _read_file_base64(upload_folder, shot.filename)
            screenshots_data.append({
                'filename': shot.filename,
                'caption': shot.caption or '',
                'position': shot.position or 0,
                'content_base64': (
                    file_info['content_base64'] if file_info is not None else None
                ),
            })
        projects_data.append({
            'title': project.title,
            'description': project.description or '',
            'repo_url': project.repo_url or '',
            'site_url': project.site_url or '',
            'position': project.position or 0,
            'created_at': (
                project.created_at.isoformat() if project.created_at else None
            ),
            'screenshots': screenshots_data,
        })

    return {
        'version': BACKUP_VERSION,
        'exported_at': datetime.utcnow().isoformat() + 'Z',
        'profile': profile_data,
        'users': [
            {'username': user.username, 'password_hash': user.password_hash}
            for user in users
        ],
        'specializations': [
            {
                'name': spec.name,
                'description': spec.description or '',
                'is_primary': bool(spec.is_primary),
                'position': spec.position or 0,
            }
            for spec in specializations
        ],
        'services': [
            {
                'name': service.name,
                'description': service.description or '',
                'position': service.position or 0,
            }
            for service in services
        ],
        'projects': projects_data,
    }


# --------------------------------------------------------------------------- #
# Импорт
# --------------------------------------------------------------------------- #
def _require_str(value: Any, field: str, default: str = '') -> str:
    if value is None:
        return default
    if not isinstance(value, str):
        raise BackupError(f'Поле «{field}» должно быть строкой.')
    return value


def _require_int(value: Any, field: str, default: int = 0) -> int:
    if value is None:
        return default
    if isinstance(value, bool):
        return int(value)
    try:
        return int(value)
    except (TypeError, ValueError) as error:
        raise BackupError(f'Поле «{field}» должно быть целым числом.') from error


def _decode_base64(data: Any, field: str) -> bytes:
    if not isinstance(data, str):
        raise BackupError(f'Поле «{field}» должно содержать base64-строку.')
    try:
        return base64.b64decode(data, validate=True)
    except (binascii.Error, ValueError) as error:
        raise BackupError(f'Некорректные base64-данные в поле «{field}».') from error


def _safe_filename(raw: Any) -> str:
    name = secure_filename(os.path.basename(_require_str(raw, 'filename')))
    if not name:
        name = uuid.uuid4().hex + '.png'
    return name


def _parse_image(data: Any, field: str) -> Optional[Tuple[str, bytes]]:
    if data is None:
        return None
    if not isinstance(data, dict):
        raise BackupError(f'Поле «{field}» должно быть объектом или null.')
    filename = _safe_filename(data.get('filename'))
    content = _decode_base64(data.get('content_base64'), f'{field}.content_base64')
    return filename, content


def _parse_datetime(value: Any) -> Optional[datetime]:
    if not value:
        return None
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.rstrip('Z'))
    except ValueError:
        return None


def _parse_payload(payload: Any) -> Dict[str, Any]:
    """Проверяет структуру JSON и готовит данные к записи в БД."""
    if not isinstance(payload, dict):
        raise BackupError('Корневой элемент JSON должен быть объектом.')

    profile_raw = payload.get('profile')
    if not isinstance(profile_raw, dict):
        raise BackupError('Раздел «profile» отсутствует или имеет неверный формат.')

    users_raw = payload.get('users')
    if not isinstance(users_raw, list):
        raise BackupError('Раздел «users» отсутствует или имеет неверный формат.')

    specializations_raw = payload.get('specializations', [])
    services_raw = payload.get('services', [])
    projects_raw = payload.get('projects', [])
    if not isinstance(specializations_raw, list):
        raise BackupError('Раздел «specializations» должен быть массивом.')
    if not isinstance(services_raw, list):
        raise BackupError('Раздел «services» должен быть массивом.')
    if not isinstance(projects_raw, list):
        raise BackupError('Раздел «projects» должен быть массивом.')

    profile = {
        'full_name': _require_str(profile_raw.get('full_name'), 'profile.full_name'),
        'headline': _require_str(profile_raw.get('headline'), 'profile.headline'),
        'niche': _require_str(profile_raw.get('niche'), 'profile.niche'),
        'benefit': _require_str(profile_raw.get('benefit'), 'profile.benefit'),
        'about': _require_str(profile_raw.get('about'), 'profile.about'),
        'email': _require_str(profile_raw.get('email'), 'profile.email'),
        'phone': _require_str(profile_raw.get('phone'), 'profile.phone'),
        'telegram': _require_str(profile_raw.get('telegram'), 'profile.telegram'),
        'github': _require_str(profile_raw.get('github'), 'profile.github'),
        'avatar': _parse_image(profile_raw.get('avatar'), 'profile.avatar'),
    }

    users: List[Dict[str, str]] = []
    seen_usernames: set[str] = set()
    for index, item in enumerate(users_raw):
        if not isinstance(item, dict):
            raise BackupError(f'Элемент users[{index}] должен быть объектом.')
        username = _require_str(item.get('username'), f'users[{index}].username').strip()
        if not username:
            raise BackupError(f'Поле users[{index}].username не может быть пустым.')
        if username in seen_usernames:
            raise BackupError(f'Повторяющийся пользователь «{username}».')
        seen_usernames.add(username)

        password_hash = item.get('password_hash')
        password = item.get('password')
        if isinstance(password_hash, str) and password_hash:
            hashed = password_hash
        elif isinstance(password, str) and password:
            hashed = generate_password_hash(password)
        else:
            raise BackupError(
                f'Для пользователя «{username}» не указан password_hash.'
            )
        users.append({'username': username, 'password_hash': hashed})

    specializations: List[Dict[str, Any]] = []
    for index, item in enumerate(specializations_raw):
        if not isinstance(item, dict):
            raise BackupError(
                f'Элемент specializations[{index}] должен быть объектом.'
            )
        name = _require_str(item.get('name'), f'specializations[{index}].name').strip()
        if not name:
            raise BackupError(
                f'Поле specializations[{index}].name не может быть пустым.'
            )
        specializations.append({
            'name': name,
            'description': _require_str(
                item.get('description'), f'specializations[{index}].description'
            ),
            'is_primary': bool(item.get('is_primary', False)),
            'position': _require_int(
                item.get('position'), f'specializations[{index}].position', index
            ),
        })

    services: List[Dict[str, Any]] = []
    for index, item in enumerate(services_raw):
        if not isinstance(item, dict):
            raise BackupError(f'Элемент services[{index}] должен быть объектом.')
        name = _require_str(item.get('name'), f'services[{index}].name').strip()
        if not name:
            raise BackupError(f'Поле services[{index}].name не может быть пустым.')
        services.append({
            'name': name,
            'description': _require_str(
                item.get('description'), f'services[{index}].description'
            ),
            'position': _require_int(
                item.get('position'), f'services[{index}].position', index
            ),
        })

    projects: List[Dict[str, Any]] = []
    for index, item in enumerate(projects_raw):
        if not isinstance(item, dict):
            raise BackupError(f'Элемент projects[{index}] должен быть объектом.')
        title = _require_str(item.get('title'), f'projects[{index}].title').strip()
        if not title:
            raise BackupError(f'Поле projects[{index}].title не может быть пустым.')

        screenshots_raw = item.get('screenshots', [])
        if not isinstance(screenshots_raw, list):
            raise BackupError(
                f'Поле projects[{index}].screenshots должно быть массивом.'
            )
        screenshots: List[Dict[str, Any]] = []
        for shot_index, shot in enumerate(screenshots_raw):
            if not isinstance(shot, dict):
                raise BackupError(
                    f'Элемент projects[{index}].screenshots[{shot_index}] '
                    'должен быть объектом.'
                )
            filename = _safe_filename(
                shot.get('filename') or (uuid.uuid4().hex + '.png')
            )
            content_raw = shot.get('content_base64')
            content = (
                _decode_base64(
                    content_raw,
                    f'projects[{index}].screenshots[{shot_index}].content_base64',
                )
                if content_raw is not None
                else None
            )
            screenshots.append({
                'filename': filename,
                'caption': _require_str(
                    shot.get('caption'),
                    f'projects[{index}].screenshots[{shot_index}].caption',
                ),
                'position': _require_int(
                    shot.get('position'),
                    f'projects[{index}].screenshots[{shot_index}].position',
                    shot_index,
                ),
                'content': content,
            })

        projects.append({
            'title': title,
            'description': _require_str(
                item.get('description'), f'projects[{index}].description'
            ),
            'repo_url': _require_str(
                item.get('repo_url'), f'projects[{index}].repo_url'
            ),
            'site_url': _require_str(
                item.get('site_url'), f'projects[{index}].site_url'
            ),
            'position': _require_int(
                item.get('position'), f'projects[{index}].position', index
            ),
            'created_at': _parse_datetime(item.get('created_at')),
            'screenshots': screenshots,
        })

    return {
        'profile': profile,
        'users': users,
        'specializations': specializations,
        'services': services,
        'projects': projects,
    }


def _clear_upload_folder(upload_folder: str) -> None:
    os.makedirs(upload_folder, exist_ok=True)
    for entry in os.scandir(upload_folder):
        if entry.is_file() and entry.name != '.gitkeep':
            try:
                os.remove(entry.path)
            except OSError:
                pass


def _write_file(upload_folder: str, filename: str, content: bytes) -> None:
    os.makedirs(upload_folder, exist_ok=True)
    with open(os.path.join(upload_folder, filename), 'wb') as file:
        file.write(content)


def import_data(payload: Any, upload_folder: str) -> Dict[str, int]:
    """Полностью заменяет данные приложения содержимым резервной копии."""
    data = _parse_payload(payload)

    # Прошлые данные (включая сообщения и историю чата) уничтожаются.
    ChatMessage.query.delete()
    AssistantQuery.query.delete()
    Message.query.delete()
    Screenshot.query.delete()
    Project.query.delete()
    Service.query.delete()
    Specialization.query.delete()
    Profile.query.delete()
    User.query.delete()
    db.session.expunge_all()

    _clear_upload_folder(upload_folder)

    profile_data = data['profile']
    avatar_filename = ''
    avatar = profile_data['avatar']
    if avatar is not None:
        avatar_filename, avatar_content = avatar
        _write_file(upload_folder, avatar_filename, avatar_content)

    profile = Profile(
        full_name=profile_data['full_name'],
        headline=profile_data['headline'],
        niche=profile_data['niche'],
        benefit=profile_data['benefit'],
        about=profile_data['about'],
        email=profile_data['email'],
        phone=profile_data['phone'],
        telegram=profile_data['telegram'],
        github=profile_data['github'],
        avatar=avatar_filename,
    )
    db.session.add(profile)

    for user_data in data['users']:
        db.session.add(
            User(
                username=user_data['username'],
                password_hash=user_data['password_hash'],
            )
        )

    for spec_data in data['specializations']:
        db.session.add(
            Specialization(
                name=spec_data['name'],
                description=spec_data['description'],
                is_primary=spec_data['is_primary'],
                position=spec_data['position'],
            )
        )

    for service_data in data['services']:
        db.session.add(
            Service(
                name=service_data['name'],
                description=service_data['description'],
                position=service_data['position'],
            )
        )

    for project_data in data['projects']:
        project = Project(
            title=project_data['title'],
            description=project_data['description'],
            repo_url=project_data['repo_url'],
            site_url=project_data['site_url'],
            position=project_data['position'],
        )
        if project_data['created_at'] is not None:
            project.created_at = project_data['created_at']
        db.session.add(project)
        db.session.flush()
        for shot_data in project_data['screenshots']:
            if shot_data['content'] is not None:
                _write_file(
                    upload_folder, shot_data['filename'], shot_data['content']
                )
            project.screenshots.append(
                Screenshot(
                    filename=shot_data['filename'],
                    caption=shot_data['caption'],
                    position=shot_data['position'],
                )
            )

    db.session.commit()

    return {
        'users': len(data['users']),
        'specializations': len(data['specializations']),
        'services': len(data['services']),
        'projects': len(data['projects']),
        'screenshots': sum(
            len(project['screenshots']) for project in data['projects']
        ),
    }
