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

import uuid
from typing import Any, Dict, List

from flask import Blueprint, current_app, jsonify, request, session

from extensions import csrf, db
from models import ChatMessage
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
def get_history():
    """Возвращает историю диалога текущей сессии."""
    session_id = _get_session_id()
    return jsonify({'messages': _serialize_history(session_id)})


@api_bp.route('/api/chat', methods=['POST'])
def chat():
    """Принимает вопрос и возвращает ответ RAG-ассистента."""
    data = request.get_json(silent=True) or {}
    question = (data.get('question') or '').strip()
    if not question:
        return (
            jsonify({'error': 'Поле «question» обязательно и не может быть пустым.'}),
            400,
        )

    session_id = _get_session_id()
    history = _load_history(session_id)

    try:
        answer, sources = answer_question(question, history)
    except RagError as error:
        return jsonify({'error': str(error)}), 503
    except Exception:  # noqa: BLE001
        current_app.logger.exception('Ошибка при обращении к RAG-ассистенту')
        return jsonify({'error': 'Внутренняя ошибка при обращении к ассистенту.'}), 500

    # Сохраняем вопрос и ответ в историю диалога.
    db.session.add(ChatMessage(session_id=session_id, role='user', content=question))
    db.session.add(ChatMessage(session_id=session_id, role='assistant', content=answer))
    db.session.commit()

    return jsonify({'answer': answer, 'sources': sources})


@api_bp.route('/api/chat', methods=['DELETE'])
def clear_history():
    """Очищает историю диалога текущей сессии."""
    session_id = _get_session_id()
    ChatMessage.query.filter_by(session_id=session_id).delete()
    db.session.commit()
    return jsonify({'status': 'cleared'})
