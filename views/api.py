"""Асинхронный JSON-API для диалога с RAG-ассистентом.

Маршруты
--------
* ``POST   /api/chat`` — принимает вопрос, возвращает ответ и источники;
* ``GET    /api/chat`` — возвращает историю текущей сессии;
* ``DELETE /api/chat`` — очищает историю текущей сессии.

Диалог полностью повторяет поведение командной строки (``rag_cli.py chat``):
ответ формируется с опорой на базу знаний ChromaDB, а история реплик
сохраняется на сервере (таблица ``chat_messages``) и привязывается к сессии
браузера, поэтому каждый посетитель ведёт отдельный диалог.
"""

from __future__ import annotations

import time
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from quart import Blueprint, current_app, jsonify, request, session

from extensions import csrf, db
from models import AssistantQuery, ChatMessage
from rag_service import RagError, answer_question

api_bp = Blueprint('api', __name__)

# API не использует cookie-аутентификацию и вызывается как обычный JSON-сервис
# (в том числе из внешних инструментов), поэтому защита от CSRF для него
# отключена. Эндпоинт не выполняет привилегированных действий над данными.
csrf.exempt(api_bp)

# Сколько последних реплик истории передавать модели в качестве контекста.
HISTORY_LIMIT = 20

SESSION_KEY = 'chat_session_id'


def _get_session_id() -> str:
    """Возвращает идентификатор чат-сессии, создавая его при необходимости."""
    session_id = session.get(SESSION_KEY)
    if not session_id:
        session_id = uuid.uuid4().hex
        session[SESSION_KEY] = session_id
    return session_id


def _get_client_ip() -> str:
    """Определяет IP-адрес клиента с учётом возможного обратного прокси."""
    forwarded = request.headers.get('X-Forwarded-For', '')
    if forwarded:
        # В заголовке может быть цепочка адресов — берём первый (исходный).
        return forwarded.split(',')[0].strip()
    return request.remote_addr or ''


def _check_rate_limit(ip_address: str) -> Optional[tuple]:
    """Проверяет лимиты запросов к чат-боту для указанного IP-адреса.

    Возвращает ``(сообщение, Retry-After)``, если лимит исчерпан, иначе ``None``.
    Количество обращений считается по журналу ``assistant_queries``:
    не более N запросов за последнюю минуту и не более M за текущие сутки (UTC).
    Значение лимита 0 отключает соответствующую проверку.
    """
    minute_limit = int(current_app.config.get('CHAT_RATE_LIMIT_PER_MINUTE', 10))
    day_limit = int(current_app.config.get('CHAT_RATE_LIMIT_PER_DAY', 100))
    now = datetime.utcnow()
    base_query = AssistantQuery.query.filter(
        AssistantQuery.ip_address == ip_address
    )

    if minute_limit > 0:
        window_start = now - timedelta(minutes=1)
        count = base_query.filter(
            AssistantQuery.created_at >= window_start
        ).count()
        if count >= minute_limit:
            return (
                f'Превышен лимит запросов: не более {minute_limit} в минуту. '
                'Попробуйте позже.',
                60,
            )

    if day_limit > 0:
        day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        count = base_query.filter(
            AssistantQuery.created_at >= day_start
        ).count()
        if count >= day_limit:
            return (
                f'Превышен суточный лимит запросов: не более {day_limit} в сутки. '
                'Попробуйте завтра.',
                3600,
            )

    return None


def _load_history(session_id: str, limit: int = HISTORY_LIMIT) -> List[Dict[str, str]]:
    """Загружает последние ``limit`` реплик диалога в хронологическом порядке."""
    rows = (
        ChatMessage.query
        .filter_by(session_id=session_id)
        .order_by(ChatMessage.id.desc())
        .limit(limit)
        .all()
    )
    rows.reverse()
    return [{'role': row.role, 'content': row.content} for row in rows]


def _serialize_history(session_id: str) -> List[Dict[str, Any]]:
    """Возвращает полную историю сессии для отображения на клиенте."""
    rows = (
        ChatMessage.query
        .filter_by(session_id=session_id)
        .order_by(ChatMessage.id.asc())
        .all()
    )
    return [
        {
            'id': row.id,
            'role': row.role,
            'content': row.content,
            'created_at': row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ]


@api_bp.route('/api/chat', methods=['GET'])
async def get_history():
    """Возвращает историю диалога текущей сессии."""
    session_id = _get_session_id()
    return jsonify({'messages': _serialize_history(session_id)})


@api_bp.route('/api/chat', methods=['POST'])
async def chat():
    """Принимает вопрос и возвращает ответ RAG-ассистента."""
    client_ip = _get_client_ip()
    rate_limit = _check_rate_limit(client_ip)
    if rate_limit is not None:
        message, retry_after = rate_limit
        response = jsonify({'error': message})
        response.status_code = 429
        response.headers['Retry-After'] = str(retry_after)
        return response

    data = await request.get_json(silent=True) or {}
    question = (data.get('question') or '').strip()
    if not question:
        return (
            jsonify({'error': 'Поле «question» обязательно и не может быть пустым.'}),
            400,
        )

    session_id = _get_session_id()
    history = _load_history(session_id)

    # Фиксируем момент обращения и запускаем отсчёт времени ответа.
    requested_at = datetime.utcnow()
    started = time.perf_counter()

    answer = ''
    sources: List[Dict[str, str]] = []
    status = AssistantQuery.STATUS_SUCCESS
    error_message = ''
    http_status = 200

    try:
        answer, sources = answer_question(question, history)
    except RagError as error:
        status = AssistantQuery.STATUS_ERROR
        error_message = str(error)
        http_status = 503
    except Exception:  # noqa: BLE001
        current_app.logger.exception('Ошибка при обращении к RAG-ассистенту')
        status = AssistantQuery.STATUS_ERROR
        error_message = 'Внутренняя ошибка при обращении к ассистенту.'
        http_status = 500

    response_time_ms = int((time.perf_counter() - started) * 1000)

    # Журналируем обращение к ассистенту в любом случае: и при успехе, и при
    # ошибке (тогда поле ответа остаётся пустым, а статус — 'error').
    db.session.add(
        AssistantQuery(
            created_at=requested_at,
            ip_address=client_ip,
            question=question,
            answer=answer,
            response_time_ms=response_time_ms,
            status=status,
        )
    )

    if status == AssistantQuery.STATUS_SUCCESS:
        # Историю диалога пополняем только при успешном ответе.
        db.session.add(ChatMessage(session_id=session_id, role='user', content=question))
        db.session.add(ChatMessage(session_id=session_id, role='assistant', content=answer))

    db.session.commit()

    if status == AssistantQuery.STATUS_ERROR:
        return jsonify({'error': error_message}), http_status

    return jsonify({'answer': answer, 'sources': sources})


@api_bp.route('/api/chat', methods=['DELETE'])
async def clear_history():
    """Очищает историю диалога текущей сессии."""
    session_id = _get_session_id()
    ChatMessage.query.filter_by(session_id=session_id).delete()
    db.session.commit()
    return jsonify({'status': 'cleared'})
