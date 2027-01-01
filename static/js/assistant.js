// Асинхронный клиент чата с RAG-ассистентом в виде плавающего виджета.
// Общается с JSON-API (POST/GET/DELETE /api/chat) без перезагрузки страницы.
// История диалога хранится на сервере, поэтому сохраняется при закрытии и
// повторном открытии всплывающего окна, а также при переходах между страницами.
(function () {
    'use strict';

    const API_URL = '/api/chat';

    const toggleBtn = document.getElementById('assistant-toggle');
    const panel = document.getElementById('assistant-panel');
    const closeBtn = document.getElementById('assistant-close');
    const clearBtn = document.getElementById('assistant-clear');
    const logEl = document.getElementById('chat-log');
    const formEl = document.getElementById('chat-form');
    const inputEl = document.getElementById('chat-input');
    const sendBtn = document.getElementById('chat-send');
    const statusEl = document.getElementById('chat-status');

    if (!toggleBtn || !panel) {
        return;
    }

    const GREETING = 'Здравствуйте! Задайте вопрос о моих услугах, проектах или опыте.';

    // Историю загружаем с сервера один раз при первом открытии окна.
    // Далее реплики живут в DOM, поэтому закрытие/открытие панели их сохраняет.
    let historyLoaded = false;

    /** Экранирует текст, чтобы исключить HTML-инъекцию из ответов модели. */
    function escapeHtml(text) {
        const div = document.createElement('div');
        div.textContent = text == null ? '' : String(text);
        return div.innerHTML;
    }

    /** Добавляет реплику в ленту чата. */
    function addMessage(role, content) {
        const wrapper = document.createElement('div');
        wrapper.className = 'chat-message chat-message-' + role;

        const bubble = document.createElement('div');
        bubble.className = 'chat-bubble';
        bubble.innerHTML = escapeHtml(content).replace(/\n/g, '<br>');

        wrapper.appendChild(bubble);
        logEl.appendChild(wrapper);
        logEl.scrollTop = logEl.scrollHeight;
        return wrapper;
    }

    function setStatus(text) {
        if (statusEl) {
            statusEl.textContent = text || '';
        }
    }

    function setBusy(busy) {
        inputEl.disabled = busy;
        sendBtn.disabled = busy;
    }

    /** Загружает сохранённую историю диалога текущей сессии. */
    async function loadHistory() {
        try {
            const response = await fetch(API_URL, { headers: { Accept: 'application/json' } });
            if (!response.ok) {
                return;
            }
            const data = await response.json();
            const messages = data.messages || [];
            logEl.innerHTML = '';
            messages.forEach(function (message) {
                addMessage(message.role, message.content);
            });
            if (!messages.length) {
                addMessage('assistant', GREETING);
            }
        } catch (error) {
            console.error('Не удалось загрузить историю:', error);
        }
    }

    /** Открывает всплывающую панель чата. */
    async function openPanel() {
        panel.classList.add('open');
        panel.setAttribute('aria-hidden', 'false');
        toggleBtn.setAttribute('aria-expanded', 'true');

        if (!historyLoaded) {
            historyLoaded = true;
            await loadHistory();
        }
        inputEl.focus();
    }

    /** Закрывает всплывающую панель, не удаляя историю из DOM. */
    function closePanel() {
        panel.classList.remove('open');
        panel.setAttribute('aria-hidden', 'true');
        toggleBtn.setAttribute('aria-expanded', 'false');
        toggleBtn.focus();
    }

    function togglePanel() {
        if (panel.classList.contains('open')) {
            closePanel();
        } else {
            openPanel();
        }
    }

    /** Отправляет вопрос и выводит ответ ассистента. */
    async function sendQuestion(question) {
        setBusy(true);
        setStatus('Ассистент печатает…');
        addMessage('user', question);

        try {
            const response = await fetch(API_URL, {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    Accept: 'application/json',
                },
                body: JSON.stringify({ question: question }),
            });

            const data = await response.json().catch(function () {
                return {};
            });

            if (!response.ok) {
                addMessage('assistant', 'Ошибка: ' + (data.error || ('HTTP ' + response.status)));
            } else {
                addMessage('assistant', data.answer || '(пустой ответ)');
            }
        } catch (error) {
            addMessage('assistant', 'Не удалось связаться с сервером: ' + error.message);
        } finally {
            setStatus('');
            setBusy(false);
            inputEl.focus();
        }
    }

    toggleBtn.addEventListener('click', togglePanel);
    if (closeBtn) {
        closeBtn.addEventListener('click', closePanel);
    }

    // Закрытие по клавише Esc.
    document.addEventListener('keydown', function (event) {
        if (event.key === 'Escape' && panel.classList.contains('open')) {
            closePanel();
        }
    });

    formEl.addEventListener('submit', function (event) {
        event.preventDefault();
        const question = inputEl.value.trim();
        if (!question) {
            return;
        }
        inputEl.value = '';
        sendQuestion(question);
    });

    if (clearBtn) {
        clearBtn.addEventListener('click', async function () {
            if (!window.confirm('Очистить историю диалога?')) {
                return;
            }
            try {
                await fetch(API_URL, { method: 'DELETE', headers: { Accept: 'application/json' } });
            } catch (error) {
                console.error('Не удалось очистить историю:', error);
            }
            logEl.innerHTML = '';
            addMessage('assistant', 'История очищена. Задайте новый вопрос.');
        });
    }
})();
