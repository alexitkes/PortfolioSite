#!/usr/bin/env python3
"""Утилита командной строки для работы с RAG на основе ChromaDB.

Назначение
---------
1. ``ingest`` — читает файлы с расширением ``.md`` из каталога ``data/``,
   разбивает их на чанки и сохраняет в векторное хранилище ChromaDB.
2. ``chat`` — интерактивный диалог с ИИ-ассистентом, который отвечает
   на вопросы на основе ранее загруженных чанков (RAG).

Для работы с LLM используется OpenAI-совместимый клиент, по умолчанию
обращающийся к сервису ProxyAPI. Параметры (URL сервиса, модель для
эмбеддингов, модель для ответов, токен доступа) читаются из файла ``.env``.

Примеры запуска::

    python rag_cli.py ingest
    python rag_cli.py chat

Формат чанков
-------------
Каждый чанк — это заголовок, подчёркнутый строкой из минусов, вместе с
текстом от него до конца файла или до следующего заголовка. Сама
подчёркивающая последовательность минусов в чанк не включается.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent

# Загружаем переменные окружения из .env (если файл существует).
load_dotenv(BASE_DIR / '.env')

# --- Значения по умолчанию -------------------------------------------------

DEFAULT_BASE_URL = 'https://api.proxyapi.ru/v1'
DEFAULT_EMBEDDING_MODEL = 'openai/text-embedding-3-small'
DEFAULT_CHAT_MODEL = 'openai/gpt-4o-mini'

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


# --- Работа с LLM ----------------------------------------------------------


def get_client():
    """Создаёт OpenAI-совместимый клиент на основе настроек из ``.env``."""
    from openai import OpenAI

    if not API_KEY:
        sys.exit(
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
    """Возвращает существующую коллекцию или завершает работу с ошибкой."""
    try:
        return chroma_client.get_collection(COLLECTION_NAME)
    except Exception:
        sys.exit(
            f'Коллекция «{COLLECTION_NAME}» не найдена. Сначала выполните '
            f'загрузку: python rag_cli.py ingest'
        )


# --- Команда: ingest -------------------------------------------------------


def cmd_ingest(args: argparse.Namespace) -> None:
    """Читает .md-файлы, разбивает на чанки и сохраняет в ChromaDB."""
    client = get_client()
    chroma_client = get_chroma_client()

    md_files = sorted(DATA_DIR.glob('*.md'))
    if not md_files:
        print(f'В каталоге «{DATA_DIR}» не найдено файлов с расширением .md.')
        return

    # Пересоздаём коллекцию, чтобы повторная загрузка не дублировала данные.
    try:
        chroma_client.delete_collection(COLLECTION_NAME)
    except Exception:
        pass
    collection = chroma_client.get_or_create_collection(COLLECTION_NAME)

    total_chunks = 0
    for path in md_files:
        text = path.read_text(encoding='utf-8')
        chunks = split_markdown_into_chunks(text)
        if not chunks:
            print(f'  {path.name}: заголовков не найдено, файл пропущен.')
            continue

        documents = [chunk['content'] for chunk in chunks]
        embeddings = embed_texts(client, documents)
        ids = [f'{path.name}:{index}' for index in range(len(chunks))]
        metadatas: List[Dict[str, Any]] = [
            {
                'source': path.name,
                'title': chunk['title'],
                'chunk_index': index,
            }
            for index, chunk in enumerate(chunks)
        ]

        collection.add(
            ids=ids,
            documents=documents,
            embeddings=embeddings,
            metadatas=metadatas,
        )
        total_chunks += len(chunks)
        print(f'  {path.name}: загружено чанков — {len(chunks)}.')

    print(
        f'Готово. Всего чанков: {total_chunks}. '
        f'Коллекция «{COLLECTION_NAME}» в хранилище «{CHROMA_DIR}».'
    )


# --- Команда: chat ---------------------------------------------------------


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


def cmd_chat(args: argparse.Namespace) -> None:
    """Интерактивный чат с ИИ-ассистентом на основе загруженных чанков."""
    client = get_client()
    chroma_client = get_chroma_client()
    collection = get_collection(chroma_client)

    top_k = args.top_k if args.top_k is not None else TOP_K

    print('ИИ-ассистент на основе RAG готов к работе.')
    print('Введите вопрос или «exit» для выхода.\n')

    history: List[Dict[str, str]] = []

    while True:
        try:
            question = input('Вы: ').strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break

        if not question:
            continue
        if question.lower() in {'exit', 'quit', 'выход', 'q'}:
            break

        # Ищем наиболее близкие чанки.
        query_embedding = embed_texts(client, [question])[0]
        result = collection.query(
            query_embeddings=[query_embedding],
            n_results=top_k,
        )
        documents = (result.get('documents') or [[]])[0]
        metadatas = (result.get('metadatas') or [[]])[0]

        context = build_context(documents, metadatas)
        if args.show_sources and documents:
            print(f'[найдено чанков: {len(documents)}]')

        messages: List[Dict[str, str]] = [{'role': 'system', 'content': SYSTEM_PROMPT}]
        if context:
            messages.append(
                {
                    'role': 'system',
                    'content': f'Контекст из базы знаний:\n\n{context}',
                }
            )
        messages.extend(history)
        messages.append({'role': 'user', 'content': question})

        print('Ассистент: ', end='', flush=True)
        answer_parts: List[str] = []
        try:
            stream = client.chat.completions.create(
                model=CHAT_MODEL,
                messages=messages,
                stream=True,
            )
            for chunk in stream:
                # Некоторые чанки (например, финальные служебные с данными
                # об использовании токенов) приходят с пустым списком choices.
                if not chunk.choices:
                    continue
                delta = chunk.choices[0].delta.content or ''
                if delta:
                    print(delta, end='', flush=True)
                    answer_parts.append(delta)
        except Exception as error:  # noqa: BLE001
            print(f'\nОшибка при обращении к LLM: {error}')
            continue

        print()
        answer = ''.join(answer_parts)
        history.append({'role': 'user', 'content': question})
        history.append({'role': 'assistant', 'content': answer})


# --- Разбор аргументов и точка входа --------------------------------------


def build_parser() -> argparse.ArgumentParser:
    """Собирает парсер аргументов командной строки."""
    parser = argparse.ArgumentParser(
        description=(
            'Утилита RAG: загрузка .md-файлов в ChromaDB и интерактивный '
            'чат с ИИ-ассистентом.'
        ),
    )
    subparsers = parser.add_subparsers(dest='command', required=True)

    ingest_parser = subparsers.add_parser(
        'ingest',
        help='Считать .md-файлы из data/, разбить на чанки и сохранить в ChromaDB.',
    )
    ingest_parser.set_defaults(func=cmd_ingest)

    chat_parser = subparsers.add_parser(
        'chat',
        help='Запустить интерактивный диалог с ИИ-ассистентом (RAG).',
    )
    chat_parser.add_argument(
        '-k',
        '--top-k',
        type=int,
        default=None,
        help='Сколько чанков извлекать из ChromaDB (по умолчанию из .env).',
    )
    chat_parser.add_argument(
        '--show-sources',
        action='store_true',
        help='Показывать количество найденных чанков для каждого вопроса.',
    )
    chat_parser.set_defaults(func=cmd_chat)

    return parser


def main() -> None:
    """Точка входа CLI-утилиты."""
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == '__main__':
    main()
