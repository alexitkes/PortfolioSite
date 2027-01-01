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

Вся работа с моделью, векторным хранилищем и разбиение Markdown на чанки
вынесены в общий модуль :mod:`rag_service`, который также использует
веб-приложение (см. ``views/api.py``).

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
import sys
from typing import Any, Dict, List

import rag_service as rag


# --- Команда: ingest -------------------------------------------------------


def cmd_ingest(args: argparse.Namespace) -> None:
    """Читает .md-файлы, разбивает на чанки и сохраняет в ChromaDB."""
    try:
        client = rag.get_client()
    except rag.RagError as error:
        sys.exit(str(error))

    chroma_client = rag.get_chroma_client()

    md_files = sorted(rag.DATA_DIR.glob('*.md'))
    if not md_files:
        print(f'В каталоге «{rag.DATA_DIR}» не найдено файлов с расширением .md.')
        return

    # Пересоздаём коллекцию, чтобы повторная загрузка не дублировала данные.
    try:
        chroma_client.delete_collection(rag.COLLECTION_NAME)
    except Exception:
        pass
    collection = chroma_client.get_or_create_collection(rag.COLLECTION_NAME)

    total_chunks = 0
    for path in md_files:
        text = path.read_text(encoding='utf-8')
        chunks = rag.split_markdown_into_chunks(text)
        if not chunks:
            print(f'  {path.name}: заголовков не найдено, файл пропущен.')
            continue

        documents = [chunk['content'] for chunk in chunks]
        embeddings = rag.embed_texts(client, documents)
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
        f'Коллекция «{rag.COLLECTION_NAME}» в хранилище «{rag.CHROMA_DIR}».'
    )


# --- Команда: chat ---------------------------------------------------------


def cmd_chat(args: argparse.Namespace) -> None:
    """Интерактивный чат с ИИ-ассистентом на основе загруженных чанков."""
    try:
        client = rag.get_client()
        chroma_client = rag.get_chroma_client()
        collection = rag.get_collection(chroma_client)
    except rag.RagError as error:
        sys.exit(str(error))

    top_k = args.top_k if args.top_k is not None else rag.TOP_K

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
        documents, metadatas = rag.retrieve(client, collection, question, top_k)
        context = rag.build_context(documents, metadatas)
        if args.show_sources and documents:
            print(f'[найдено чанков: {len(documents)}]')

        messages = rag.build_messages(question, context, history)

        print('Ассистент: ', end='', flush=True)
        answer_parts: List[str] = []
        try:
            stream = client.chat.completions.create(
                model=rag.CHAT_MODEL,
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
