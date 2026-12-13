/**
 * Real-time chat via WebSocket: connection, reconnect, message send/receive, typing, read receipts.
 * Single-process only: multi-worker broadcasting requires a shared broker (not implemented).
 */

(function() {
  if (typeof window === 'undefined') return;

  let ws = null;
  let reconnectTimer = null;
  let reconnectDelay = 1000;
  let heartbeatTimer = null;
  const MAX_RECONNECT_DELAY = 30000;

  // Typing state
  let localTyping = false;
  let typingStopTimer = null;
  let remoteTypingTimer = null;
  let readTimer = null;
  const TYPING_STOP_DELAY = 1400;  // ms after last keystroke before we send typing.stop
  const REMOTE_TYPING_TIMEOUT = 5000;  // ms before we assume the other user stopped typing

  function connect() {
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const wsUrl = `${protocol}//${window.location.host}/ws/chat/`;

    ws = new WebSocket(wsUrl);

    ws.onopen = () => {
      console.log('WebSocket connected');
      reconnectDelay = 1000;
      startHeartbeat();
    };

    ws.onmessage = (event) => {
      try {
        const msg = JSON.parse(event.data);
        handleEvent(msg);
      } catch (e) {
        console.error('WebSocket message parse error:', e);
      }
    };

    ws.onerror = (error) => {
      console.error('WebSocket error:', error);
    };

    ws.onclose = () => {
      console.log('WebSocket closed, reconnecting...');
      stopHeartbeat();
      scheduleReconnect();
    };
  }

  function scheduleReconnect() {
    if (reconnectTimer) return;
    reconnectTimer = setTimeout(() => {
      reconnectTimer = null;
      connect();
      reconnectDelay = Math.min(reconnectDelay * 2, MAX_RECONNECT_DELAY);
    }, reconnectDelay);
  }

  function startHeartbeat() {
    heartbeatTimer = setInterval(() => {
      if (ws && ws.readyState === WebSocket.OPEN) {
        send('heartbeat.ping', {});
      }
    }, 30000);
  }

  function stopHeartbeat() {
    if (heartbeatTimer) {
      clearInterval(heartbeatTimer);
      heartbeatTimer = null;
    }
  }

  function send(type, data) {
    if (!ws || ws.readyState !== WebSocket.OPEN) {
      console.warn('WebSocket not connected, cannot send:', type);
      return;
    }
    ws.send(JSON.stringify({ type, data }));
  }

  function handleEvent(msg) {
    const { type, data } = msg;

    if (type === 'connection.ready') {
      console.log('Connection ready, user_id:', data.user_id);
    } else if (type === 'heartbeat.pong') {
      // Heartbeat acknowledged
    } else if (type === 'message.new') {
      onMessageNew(data);
    } else if (type === 'message.ack') {
      onMessageAck(data);
    } else if (type === 'message.read') {
      onMessageRead(data);
    } else if (type === 'typing.start') {
      onTypingStart(data);
    } else if (type === 'typing.stop') {
      onTypingStop(data);
    } else if (type === 'error') {
      console.error('WebSocket error event:', data.message);
    }
  }

  // Scroll the message list to the newest message. Used on page load so a
  // conversation opens at the bottom, not at the first (oldest) message.
  function scrollToLatest() {
    const container = document.getElementById('messages-container');
    if (!container) return;
    container.scrollTop = container.scrollHeight;
  }

  // Keep the list pinned to the newest message while the reader stays at the
  // bottom, and release that when they scroll up to read history. Tailwind's
  // runtime CDN can apply the container's height limit after this script runs,
  // so the position is re-pinned whenever the list's size changes.
  let stickToBottom = true;

  function setupScrollBehaviour() {
    const container = document.getElementById('messages-container');
    if (!container) return;

    container.addEventListener('scroll', () => {
      const distance = container.scrollHeight - container.scrollTop - container.clientHeight;
      stickToBottom = distance < 40;
    });

    if (typeof ResizeObserver !== 'undefined') {
      new ResizeObserver(() => {
        if (stickToBottom) container.scrollTop = container.scrollHeight;
      }).observe(container);
    }

    // Stylesheets (Tailwind's CDN runtime) can land after this runs; re-pin once
    // the page has fully loaded and once more on the next paint.
    window.addEventListener('load', scrollToLatest);
    requestAnimationFrame(scrollToLatest);

    scrollToLatest();
  }

  // Render one message into the visible conversation. Returns true when it was
  // the viewer's own message. No-op when the conversation isn't on screen.
  function renderMessage(data) {
    const root = document.getElementById('chat-root');
    const container = document.getElementById('messages-container');
    if (!container || !root || data.conversation_id !== root.dataset.conversationId) return false;

    const isMine = data.sender_id === root.dataset.currentUserId;
    const tz = root.dataset.timezone || 'UTC';
    const msgDiv = document.createElement('div');
    msgDiv.className = `flex ${isMine ? 'justify-end' : ''}`;
    msgDiv.innerHTML = `
      <div class="max-w-[75%] rounded-lg px-4 py-2 text-sm ${isMine ? 'bg-accent/80 text-black' : 'bg-surface border border-white/10 text-white'}"
           data-message-id="${data.message_id}">
        ${escapeHtml(data.content)}
        <div class="mt-1 text-[10px] ${isMine ? 'text-black/60' : 'text-gray-500'}">
          ${new Date(data.created_at).toLocaleString('en-US', { timeZone: tz, year: 'numeric', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', hour12: true })}
        </div>
      </div>`;
    container.appendChild(msgDiv);
    if (stickToBottom) container.scrollTop = container.scrollHeight;
    return isMine;
  }

  function onMessageNew(data) {
    const root = document.getElementById('chat-root');
    const isMine = renderMessage(data);

    if (root && data.conversation_id === root.dataset.conversationId) {
      // Viewing this conversation: the other person's message is instantly
      // visible, so mark it read so the badge clears.
      if (!isMine) {
        clearTimeout(readTimer);
        readTimer = setTimeout(() => {
          send('message.read', {
            conversation_id: root.dataset.conversationId,
            message_id: data.message_id
          });
          refreshBadge();
        }, 300);
      }
    } else {
      // Inbox or another conversation — refresh the badge instead.
      refreshBadge();
    }
  }

  function escapeHtml(str) {
    const div = document.createElement('div');
    div.textContent = str;
    return div.innerHTML;
  }

  function onMessageAck(data) {
    // The message is persisted server-side; render the sender's own copy now.
    renderMessage(data);
  }

  function onMessageRead(data) {
    console.log('Message read:', data);
  }

  function isOtherTyping(data) {
    const root = document.getElementById('chat-root');
    return root &&
      data.conversation_id === root.dataset.conversationId &&
      data.user_id === root.dataset.otherId;
  }

  function clearTypingIndicator() {
    const indicator = document.getElementById('typing-indicator');
    if (indicator) {
      indicator.textContent = '';
      indicator.classList.add('hidden');
    }
  }

  function onTypingStart(data) {
    if (!isOtherTyping(data)) return;

    const indicator = document.getElementById('typing-indicator');
    if (!indicator) return;

    indicator.textContent = 'Typing…';
    indicator.classList.remove('hidden');
    clearTimeout(remoteTypingTimer);
    remoteTypingTimer = setTimeout(clearTypingIndicator, REMOTE_TYPING_TIMEOUT);
  }

  function onTypingStop(data) {
    if (!isOtherTyping(data)) return;

    clearTimeout(remoteTypingTimer);
    clearTypingIndicator();
  }

  function stopTyping() {
    clearTimeout(typingStopTimer);

    const root = document.getElementById('chat-root');
    if (localTyping && root && isConnected()) {
      send('typing.stop', { conversation_id: root.dataset.conversationId });
    }
    localTyping = false;
  }

  function refreshBadge() {
    // Ask the server to re-render the header badge counts. A full page reload would
    // be heavy; instead we reload the badge via a lightweight fetch and update in place.
    fetch('/notifications/unread/')
      .then(r => r.json())
      .then(data => {
        if (typeof data.unread_messages === 'number') {
          const badge = document.querySelector('[data-badge="messages"]');
          if (badge) {
            badge.textContent = data.unread_messages;
            badge.style.display = data.unread_messages > 0 ? '' : 'none';
          }
        }
      })
      .catch(() => {});
  }

  // Send via WebSocket when form submitted
  function setupComposer() {
    const form = document.getElementById('composer');
    const input = document.getElementById('composer-input');
    const root = document.getElementById('chat-root');
    if (!form || !input || !root) return;

    // Send typing.start when the user types, typing.stop after a pause.
    input.addEventListener('input', () => {
      if (!input.value.trim()) {
        stopTyping();
        return;
      }

      if (!localTyping && isConnected()) {
        send('typing.start', { conversation_id: root.dataset.conversationId });
        localTyping = true;
      }

      clearTimeout(typingStopTimer);
      typingStopTimer = setTimeout(stopTyping, TYPING_STOP_DELAY);
    });

    input.addEventListener('blur', stopTyping);

    form.addEventListener('submit', (e) => {
      e.preventDefault();
      const content = input.value.trim();
      stopTyping();

      if (!content || !isConnected()) {
        form.submit(); // Fall back to HTTP POST
        return;
      }
      const conversationId = root.dataset.conversationId;
      const clientMsgId = `${Date.now()}-${Math.random().toString(36).slice(2)}`;
      send('message.send', { conversation_id: conversationId, content, client_msg_id: clientMsgId });
      input.value = '';
    });
  }

  function isConnected() {
    return ws && ws.readyState === WebSocket.OPEN;
  }

  // Public API
  window.ChatWebSocket = {
    connect,
    send,
    isConnected,
  };

  // Auto-connect if on any messaging page (inbox or conversation)
  if (window.location.pathname.startsWith('/messages/')) {
    setTimeout(() => {
      // Open the conversation at the newest message, like every real chat app.
      // Independent of the socket: the proxy may block the upgrade entirely.
      setupScrollBehaviour();

      connect();
      // Only set up the composer if we're on a conversation page, not the inbox
      if (window.location.pathname !== '/messages/') {
        setupComposer();
      }
    }, 100);
  }
})();
