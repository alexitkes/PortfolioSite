"""Общий модуль RAG-ассистента.

Содержит логику, разделяемую между консольной утилитой ``rag_cli.py`` и
веб-приложением (API-обработчик ``views/api.py``):

* работа с OpenAI-совместимым клиентом (эмбеддинги и ответы модели);
* доступ к векторному хранилищу ChromaDB;
* разбиение Markdown на чанки для загрузки базы знаний;
* полный цикл ответа на вопрос с опорой на контекст (RAG).

Параметры (URL сервиса, модели, токен доступа, каталоги) читаются из файла
``.env`` так же, как это делает ``rag_cli.py``.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any, Dict, List, Tuple

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent

# Загружаем переменные окружения из .env (если файл существует).
load_dotenv(BASE_DIR / '.env')

# --- Значения по умолчанию -------------------------------------------------

DEFAULT_BASE_URL = 'https://api.proxyapi.ru/openai/v1'
DEFAULT_EMBEDDING_MODEL = 'text-embedding-3-small'
DEFAULT_CHAT_MODEL = 'gpt-4o-mini'

# --- Конфигурация из переменных окружения ---------------------------------

DATA_DIR = Path(os.environ.get('RAG_DATA_DIR', str(BASE_DIR / 'data')))
CHROMA_DIR = Path(os.environ.get('CHROMA_DIR', str(BASE_DIR / 'chroma_db')))
COLLECTION_NAME = os.environ.get('CHROMA_COLLECTION', 'documents')
TOP_K = int(os.environ.get('RAG_TOP_K', '4'))

BASE_URL = os.environ.get('OPENAI_BASE_URL', DEFAULT_BASE_URL)
API_KEY = os.environ.get('OPENAI_API_KEY', '')
EMBEDDING_MODEL = os.environ.get('EMBEDDING_MODEL', DEFAULT_EMBEDDING_MODEL)
CHAT_MODEL = os.environ.get('CHAT_MODEL', DEFAULT_CHAT_MODEL)

# Строка, целиком состоящая из минусов (подчёркивание заголовка).
UNDERLINE_RE = re.compile(r'^-+\s*$')

SYSTEM_PROMPT = (
    'Ты — вежливый ИИ-ассистент, который отвечает на вопросы пользователя '
    'на русском языке. Опирайся ТОЛЬКО на приведённый ниже контекст из базы '
    'знаний. Если в контексте нет ответа, честно сообщи, что не располагаешь '
    'такой информацией, и не придумывай факты.'
)


class RagError(Exception):
    """Ошибка при обращении к RAG-ассистенту.

    Используется, чтобы вызывающий код (CLI или веб-API) мог единообразно
    обрабатывать проблемы конфигурации и внешних сервисов, не прибегая к
    ``sys.exit`` внутри библиотечной логики.
    """


# --- Работа с LLM ----------------------------------------------------------


def get_client():
    """Создаёт OpenAI-совместимый клиент на основе настроек из ``.env``."""
    from openai import OpenAI

    if not API_KEY:
        raise RagError(
            'Не задан токен доступа. Укажите OPENAI_API_KEY в файле .env '
            '(см. .env.example).'
        )
    return OpenAI(api_key=API_KEY, base_url=BASE_URL)


def embed_texts(client, texts: List[str]) -> List[List[float]]:
    """Возвращает эмбеддинги для списка текстов."""
    response = client.embeddings.create(model=EMBEDDING_MODEL, input=texts)
    return [item.embedding for item in response.data]


# --- Разбиение Markdown на чанки -------------------------------------------


def split_markdown_into_chunks(text: str) -> List[Dict[str, str]]:
    """Разбивает Markdown-текст на чанки по заголовкам с подчёркиванием.

    Заголовком считается строка, следующая за которой строка целиком состоит
    из минусов. Чанк включает сам заголовок и весь текст до следующего
    заголовка (или до конца файла). Подчёркивающая линия минусов в чанк не
    попадает.
    """
    lines = text.splitlines()

    # Индексы строк-заголовков (строки, под которыми идёт линия из минусов).
    header_lines: List[int] = []
    for index in range(len(lines) - 1):
        title = lines[index].strip()
        underline = lines[index + 1].strip()
        if title and UNDERLINE_RE.match(underline):
            header_lines.append(index)

    chunks: List[Dict[str, str]] = []
    for position, header_line in enumerate(header_lines):
        end = header_lines[position + 1] if position + 1 < len(header_lines) else len(lines)
        title = lines[header_line].strip()
        # Пропускаем сам заголовок и строку подчёркивания.
        body = '\n'.join(lines[header_line + 2:end]).strip()
        content = f'{title}\n{body}' if body else title
        chunks.append({'title': title, 'content': content})

    return chunks


# --- ChromaDB --------------------------------------------------------------


def get_chroma_client():
    """Создаёт клиент ChromaDB с постоянным (persistent) хранилищем."""
    import chromadb

    CHROMA_DIR.mkdir(parents=True, exist_ok=True)
    return chromadb.PersistentClient(path=str(CHROMA_DIR))


def get_collection(chroma_client):
    """Возвращает существующую коллекцию или выбрасывает ``RagError``."""
    try:
        return chroma_client.get_collection(COLLECTION_NAME)
    except Exception as error:  # noqa: BLE001
        raise RagError(
            f'Коллекция «{COLLECTION_NAME}» не найдена. Сначала выполните '
            f'загрузку базы знаний: python rag_cli.py ingest'
        ) from error


# --- Формирование контекста и сообщений ------------------------------------


def build_context(documents: List[str], metadatas: List[Dict[str, Any]]) -> str:
    """Формирует блок контекста из найденных чанков."""
    parts: List[str] = []
    for index, document in enumerate(documents, start=1):
        metadata = metadatas[index - 1] if index - 1 < len(metadatas) else {}
        source = metadata.get('source', 'неизвестно')
        title = metadata.get('title', '')
        header = f'[{index}] {source} — {title}' if title else f'[{index}] {source}'
        parts.append(f'{header}\n{document}')
    return '\n\n'.join(parts)


def retrieve(client, collection, question: str, top_k: int = TOP_K) -> Tuple[List[str], List[Dict[str, Any]]]:
    """Ищет наиболее близкие к вопросу чанки в коллекции."""
    query_embedding = embed_texts(client, [question])[0]
    result = collection.query(
        query_embeddings=[query_embedding],
        n_results=top_k,
    )
    documents = (result.get('documents') or [[]])[0]
    metadatas = (result.get('metadatas') or [[]])[0]
    return documents, metadatas


def build_messages(
    question: str,
    context: str,
    history: List[Dict[str, str]] | None = None,
) -> List[Dict[str, str]]:
    """Собирает список сообщений для LLM так же, как в командной строке."""
    messages: List[Dict[str, str]] = [{'role': 'system', 'content': SYSTEM_PROMPT}]
    if context:
        messages.append(
            {
                'role': 'system',
                'content': f'Контекст из базы знаний:\n\n{context}',
            }
        )
    if history:
        messages.extend(history)
    messages.append({'role': 'user', 'content': question})
    return messages


def generate_answer(client, messages: List[Dict[str, str]]) -> str:
    """Запрашивает у модели ответ на подготовленные сообщения."""
    response = client.chat.completions.create(model=CHAT_MODEL, messages=messages)
    if not response.choices:
        raise RagError('Модель не вернула ответ.')
    return response.choices[0].message.content or ''


def answer_question(
    question: str,
    history: List[Dict[str, str]] | None = None,
    top_k: int = TOP_K,
) -> Tuple[str, List[Dict[str, str]]]:
    """Полный цикл RAG: поиск контекста, запрос к LLM, возврат ответа.

    Возвращает кортеж ``(answer, sources)``, где ``sources`` — список
    источников (файл и заголовок чанка), использованных для ответа.
    """
    client = get_client()
    chroma_client = get_chroma_client()
    collection = get_collection(chroma_client)

    documents, metadatas = retrieve(client, collection, question, top_k)
    context = build_context(documents, metadatas)
    messages = build_messages(question, context, history)
    answer = generate_answer(client, messages)

    sources: List[Dict[str, str]] = []
    for metadata in metadatas:
        if not metadata:
            continue
        sources.append(
            {
                'source': str(metadata.get('source', '')),
                'title': str(metadata.get('title', '')),
            }
        )
    return answer, sources
