/**
 * Real-time chat via Server-Sent Events + HTTP REST (no WebSocket).
 *
 * One EventSource per tab carries every event for the signed-in user. The
 * browser owns reconnect and Last-Event-ID replay, so a dropped connection is
 * caught up from the server's event log automatically. All mutations are JSON
 * POSTs with the CSRF token in the body (EventSource cannot set headers).
 * Each tab holds its own stream, so every tab receives every event directly.
 */

(function() {
  if (typeof window === 'undefined') return;

  const root = document.getElementById('chat-root');
  const isConversationPage = !!root;
  const conversationId = root ? root.dataset.conversationId : null;
  const otherId = root ? root.dataset.otherId : null;
  const currentUserId = root ? root.dataset.currentUserId : null;
  const tz = root ? (root.dataset.timezone || 'UTC') : 'UTC';
  const otherName = root ? (root.dataset.otherUserName || 'They') : 'They';

  // EventSource / SSE
  let es = null;
  const seenEventIds = new Set();          // durable id: values already handled (dedupe across reconnect)
  const renderedMessageIds = new Set();    // data-message-id values on screen

  // Typing
  let localTyping = false;
  let typingStopTimer = null;
  let remoteTypingTimer = null;
  const TYPING_STOP_DELAY = 1400;
  const REMOTE_TYPING_TIMEOUT = 5000;
  const TYPING_THROTTLE_MS = 2000;
  let lastTypingSent = 0;

  // Read receipts
  let readTimer = null;

  // Reconnect catch-up flag
  let needSyncOnOpen = false;

  // Ephemeral events carry no id: line. EventSource keeps the previous durable
  // id in lastEventId for them, so deduping those by id would drop every typing
  // and presence event after the first message.
  const EPHEMERAL_EVENTS = new Set(['message.typing', 'presence.change']);

  const REACTION_EMOJIS = ['👍', '❤️', '😂', '😮', '😢', '🔥', '✅', '👀'];

  // ---- CSRF ----
  function csrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute('content') : '';
  }

  // ---- fetch helper ----
  async function api(path, body) {
    const res = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'same-origin',
      body: JSON.stringify(Object.assign({}, body, { csrf_token: csrfToken() })),
    });
    if (res.status === 401) {
      showSessionExpired();
      throw new Error('Session expired');
    }
    return res.json();
  }

  function showSessionExpired() {
    let banner = document.getElementById('session-expired');
    if (!banner) {
      banner = document.createElement('div');
      banner.id = 'session-expired';
      banner.className = 'mb-3 rounded bg-red-600/20 border border-red-500/40 px-4 py-2 text-sm text-red-300';
      banner.textContent = 'Your session has expired. Reload to reconnect.';
      const container = document.getElementById('messages-container');
      if (container && container.parentNode) container.parentNode.insertBefore(banner, container);
    }
    banner.style.display = '';
  }

  // ---- SSE connection ----
  function connect() {
    es = new EventSource('/api/events/stream', { withCredentials: true });

    es.addEventListener('open', () => {
      console.log('SSE connected');
      if (needSyncOnOpen) {
        needSyncOnOpen = false;
        syncHistory();
      }
    });

    es.addEventListener('error', () => {
      // EventSource auto-reconnects; Last-Event-ID is sent by the browser.
      if (es && es.readyState === EventSource.CLOSED) {
        showSessionExpired();
      }
    });

    es.addEventListener('connection.ready', (e) => {
      console.log('Connection ready:', JSON.parse(e.data));
    });

    const handlers = {
      'message.new': onMessageNew,
      'message.ack': onMessageAck,
      'message.delivered': onMessageDelivered,
      'message.edit': onMessageEdit,
      'message.deleted': onMessageDeleted,
      'message.reaction': onMessageReaction,
      'message.read': onMessageRead,
      'message.typing': onTyping,
      'presence.change': onPresenceChange,
      'notification.new': onNotificationNew,
    };

    for (const [name, fn] of Object.entries(handlers)) {
      es.addEventListener(name, (e) => {
        const ephemeral = EPHEMERAL_EVENTS.has(name);
        // Dedupe durable events by the server's MessageEvent.id. Ephemeral
        // events share the previous durable id in EventSource, so skip them.
        if (!ephemeral && e.lastEventId && seenEventIds.has(e.lastEventId)) return;
        if (!ephemeral && e.lastEventId) seenEventIds.add(e.lastEventId);
        try { fn(JSON.parse(e.data)); } catch (err) { console.error('SSE handler error:', name, err); }
      });
    }
  }

  // ---- sync (reconnect catch-up) ----
  async function syncHistory() {
    if (!isConversationPage) return;
    try {
      const data = await api('/api/messages/sync', { conversation_id: conversationId });
      if (data.ok && Array.isArray(data.messages)) {
        // Re-render any that are missing; de-duped by renderedMessageIds.
        data.messages.forEach(m => { if (!renderedMessageIds.has(m.message_id)) renderMessage(m); });
        refreshBadge();
      }
    } catch (e) { /* session expired handled above */ }
  }

  // ---- rendering ----
  function escapeHtml(str) {
    const div = document.createElement('div');
    div.textContent = str;
    return div.innerHTML;
  }

  let stickToBottom = true;
  let pinning = false;

  // The thread opens on the newest message. Tailwind (CDN) applies max-h/overflow
  // only after this script runs, so at first paint the box is not scrollable and
  // a single scrollTop assignment is a no-op. Re-pin until the height settles.
  function pinToBottom() {
    const container = document.getElementById('messages-container');
    if (!container) return;
    pinning = true;
    container.scrollTop = container.scrollHeight;
    pinning = false;
  }

  function setupScrollBehaviour() {
    const container = document.getElementById('messages-container');
    if (!container) return;
    container.addEventListener('scroll', () => {
      if (pinning) return;
      const distance = container.scrollHeight - container.scrollTop - container.clientHeight;
      stickToBottom = distance < 40;
    });

    const settle = () => { if (stickToBottom) pinToBottom(); };

    if (typeof ResizeObserver !== 'undefined') new ResizeObserver(settle).observe(container);
    // New rows (live message, older page) change scrollHeight without resizing
    // the box, so the observer above alone would miss them.
    if (typeof MutationObserver !== 'undefined') {
      new MutationObserver(settle).observe(container, { childList: true, subtree: true });
    }
    window.addEventListener('load', settle);

    // Catch layout that lands after 'load' (CDN Tailwind, fonts, images):
    // re-pin each frame until the height has been stable for 10 frames or 3s pass.
    let lastHeight = -1;
    let stable = 0;
    const start = performance.now();
    (function tick() {
      const height = container.scrollHeight;
      settle();
      if (height === lastHeight) stable += 1; else { stable = 0; lastHeight = height; }
      if (stable < 10 && performance.now() - start < 3000) requestAnimationFrame(tick);
    })();
  }

  // ---- older messages (cursor paging through /messages/{id}/history/) ----
  // Matches messaging.HISTORY_PAGE_SIZE: a short page means nothing older.
  const HISTORY_PAGE_SIZE = 30;
  let loadingOlder = false;
  let noMoreHistory = false;
  let historyLoader = null;

  function showHistoryLoader(on) {
    // visibility, not display: the row keeps its height, so showing/hiding the
    // spinner never shifts the messages the reader is looking at.
    if (historyLoader) historyLoader.classList.toggle('invisible', !on);
  }

  async function maybeLoadOlder() {
    const container = document.getElementById('messages-container');
    if (!container || !historyLoader || loadingOlder || noMoreHistory) return;
    if (container.scrollTop > 60) return;
    loadingOlder = true;
    showHistoryLoader(true);
    try {
      // Loop rather than recurse: a short list keeps loading until the box fills
      // or the history runs out, like Messenger walking back through the thread.
      while (!noMoreHistory && (container.scrollTop <= 60 || container.scrollHeight <= container.clientHeight)) {
        const oldest = container.querySelector('[data-message-id]');
        if (!oldest) { noMoreHistory = true; break; }
        const before = oldest.dataset.messageId;
        const prevHeight = container.scrollHeight;
        const prevTop = container.scrollTop;
        const res = await fetch(
          `/messages/${otherId}/history/?before=${encodeURIComponent(before)}`,
          { credentials: 'same-origin' }
        );
        if (!res.ok) { noMoreHistory = true; break; }
        const html = await res.text();
        const holder = document.createElement('div');
        holder.innerHTML = html;
        const nodes = holder.querySelectorAll('[data-message-id]');
        if (!nodes.length) { noMoreHistory = true; break; }
        // Seed dedupe before the nodes move, so SSE replay/sync never duplicates them.
        nodes.forEach(el => renderedMessageIds.add(el.dataset.messageId));
        // The spinner stays first: older rows land just below it, above the current top.
        const anchor = historyLoader.nextSibling;
        while (holder.firstChild) container.insertBefore(holder.firstChild, anchor);
        // Keep the message the reader was looking at in place while older rows land above it.
        container.scrollTop = prevTop + (container.scrollHeight - prevHeight);
        if (nodes.length < HISTORY_PAGE_SIZE) noMoreHistory = true;
      }
    } catch (e) {
      /* stay put; the next scroll retries */
    } finally {
      loadingOlder = false;
      showHistoryLoader(false);
    }
  }

  function setupHistoryLoader() {
    const container = document.getElementById('messages-container');
    if (!container || !otherId) return;

    // Spinner pinned to the top of the list; each older page lands just beneath it.
    historyLoader = document.createElement('div');
    historyLoader.id = 'history-loader';
    historyLoader.className = 'invisible flex items-center justify-center gap-2 py-2 text-xs text-gray-400';
    historyLoader.innerHTML =
      '<span class="h-4 w-4 animate-spin rounded-full border-2 border-white/20 border-t-white/80"></span>' +
      '<span>Loading older messages…</span>';
    container.insertBefore(historyLoader, container.firstChild);

    noMoreHistory = container.querySelectorAll('[data-message-id]').length < HISTORY_PAGE_SIZE;
    container.addEventListener('scroll', maybeLoadOlder);
    // No boot-time fill: opening a thread must show the LATEST at the bottom.
    // Older pages load only when the user scrolls up, which keeps the
    // ResizeObserver able to settle the initial scroll at the bottom even
    // when Tailwind applies max-h-[60vh] after this script runs.
  }

  function statusLabel(messageId, base) {
    const el = document.querySelector(`[data-message-id="${messageId}"] [data-status]`);
    if (el) el.textContent = base;
  }

  // Render one message. Returns true when it is the viewer's own.
  function renderMessage(data) {
    const container = document.getElementById('messages-container');
    if (!container || !isConversationPage || data.conversation_id !== conversationId) return false;
    if (renderedMessageIds.has(data.message_id)) return data.sender_id === currentUserId;
    renderedMessageIds.add(data.message_id);

    const isMine = data.sender_id === currentUserId;
    const isDeleted = !!data.deleted_for_all_at;
    const time = data.created_at ? new Date(data.created_at).toLocaleString('en-US', { timeZone: tz, year: 'numeric', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit', hour12: true }) : '';
    const replyBlock = data.reply_to_message_id
      ? `<div class="mb-1 rounded bg-black/10 px-2 py-1 text-[11px] ${isMine ? 'text-black/60' : 'text-gray-400'}">↩ ${escapeHtml(data.reply_preview || '…')}</div>`
      : '';
    const edited = data.edited_at ? ' <span data-edited class="text-[9px] opacity-60">(edited)</span>' : '';

    const msgDiv = document.createElement('div');
    msgDiv.className = `flex ${isMine ? 'justify-end' : ''}`;
    msgDiv.innerHTML = `
      <div class="group max-w-[75%] rounded-lg px-4 py-2 text-sm ${isMine ? 'bg-accent/80 text-black' : 'bg-surface border border-white/10 text-white'}"
           data-message-id="${data.message_id}" data-sender-id="${data.sender_id}">
        ${isDeleted ? '<em class="opacity-60">This message was deleted</em>' : replyBlock + `<span data-body>${escapeHtml(data.content)}</span>`}
        <div class="mt-1 flex items-center gap-2 text-[10px] ${isMine ? 'text-black/60' : 'text-gray-500'}" data-meta>
          <span>${time}</span>${edited}
          ${isMine ? `<span data-status>${data.delivered_at ? 'Delivered' : 'Sent'}</span>` : ''}
        </div>
        ${!isDeleted ? `<div data-reactions class="mt-1 hidden flex-wrap gap-1"></div>
        <div class="mt-1 hidden gap-1 group-hover:flex">
          <button type="button" data-action="reply" class="text-[10px] ${isMine ? 'text-black/60' : 'text-gray-400'} hover:underline">Reply</button>
          ${isMine ? `<button type="button" data-action="edit" class="text-[10px] text-black/60 hover:underline">Edit</button>
          <button type="button" data-action="delete" class="text-[10px] text-black/60 hover:underline">Delete</button>` : ''}
        </div>
        <div class="mt-1 hidden gap-1 group-hover:flex">
          ${REACTION_EMOJIS.map(e => `<button type="button" data-emoji="${escapeHtml(e)}" class="text-xs ${isMine ? 'text-black/60' : 'text-gray-400'} hover:scale-125 transition" title="React">${escapeHtml(e)}</button>`).join('')}
        </div>` : ''}
      </div>`;
    container.appendChild(msgDiv);
    const msgEl = msgDiv.querySelector('[data-message-id]');
    if (msgEl && !isDeleted) renderReactions(msgEl, data.reactions || []);
    if (stickToBottom) container.scrollTop = container.scrollHeight;

    return isMine;
  }

  // ---- hover actions: one delegated listener covers server-rendered and live messages ----
  function messageData(el) {
    let reactions = [];
    try { reactions = JSON.parse(el.dataset.reactionsJson || '[]'); } catch (e) { /* ignore */ }
    const body = el.querySelector('[data-body]');
    return {
      message_id: el.dataset.messageId,
      sender_id: el.dataset.senderId,
      content: body ? body.textContent : '',
      reactions,
    };
  }

  function setupDelegation() {
    const container = document.getElementById('messages-container');
    if (!container) return;
    container.addEventListener('click', (e) => {
      const btn = e.target.closest('button[data-action], button[data-emoji]');
      if (!btn) return;
      const el = btn.closest('[data-message-id]');
      if (!el) return;
      if (btn.dataset.emoji) { toggleReaction(el, btn.dataset.emoji); return; }
      handleAction(btn.dataset.action, messageData(el));
    });
  }

  // ---- action dispatch (reply / edit / delete / reaction) ----
  function handleAction(action, data) {
    if (action === 'reply') setReplyTarget(data);
    else if (action === 'edit') promptEdit(data);
    else if (action === 'delete') promptDelete(data);
  }

  function setReplyTarget(data) {
    const box = document.getElementById('reply-box');
    if (!box) return;
    box.style.display = '';
    box.dataset.replyTo = data.message_id;
    box.querySelector('[data-reply-preview]').textContent = '↩ Replying to: ' + (data.content || '').slice(0, 60);
    document.getElementById('composer-input').focus();
  }

  function clearReplyTarget() {
    const box = document.getElementById('reply-box');
    if (box) { box.style.display = 'none'; delete box.dataset.replyTo; }
  }

  function applyEdit(el, content, editedAt) {
    const body = el.querySelector('[data-body]');
    if (body) body.textContent = content;
    if (!editedAt) return;
    let meta = el.querySelector('[data-edited]');
    if (!meta) {
      meta = document.createElement('span');
      meta.setAttribute('data-edited', '');
      meta.className = 'text-[9px] opacity-60';
      meta.textContent = '(edited)';
      const row = el.querySelector('[data-meta]');
      const status = el.querySelector('[data-status]');
      if (status) row.insertBefore(meta, status); else if (row) row.appendChild(meta);
    } else {
      meta.textContent = '(edited)';
    }
  }

  function promptEdit(data) {
    const next = window.prompt('Edit message:', data.content);
    if (next === null || next.trim() === '' || next === data.content) return;
    const content = next.trim();
    api('/api/messages/edit', { message_id: data.message_id, content })
      .then(res => {
        if (!res.ok) { window.alert(res.error || 'Edit failed'); return; }
        const el = document.querySelector(`[data-message-id="${data.message_id}"]`);
        if (el) applyEdit(el, content, new Date().toISOString());
      })
      .catch(() => {});
  }

  function markDeleted(el) {
    el.innerHTML = '<em class="opacity-60">This message was deleted</em>';
    delete el.dataset.reactionsJson;
  }

  function promptDelete(data) {
    const scope = window.confirm('Delete for everyone? Cancel = delete only for you.')
      ? 'everyone' : 'me';
    api('/api/messages/delete', { message_id: data.message_id, scope })
      .then(res => {
        if (!res.ok) { window.alert(res.error || 'Delete failed'); return; }
        const el = document.querySelector(`[data-message-id="${data.message_id}"]`);
        if (!el) return;
        if (scope === 'everyone') {
          markDeleted(el);
        } else {
          const wrap = el.closest('.flex');
          (wrap || el).remove();
        }
      })
      .catch(() => {});
  }

  // ---- reactions ----
  function reactionCounts(reactions) {
    const counts = {};
    reactions.forEach(r => { counts[r.emoji] = (counts[r.emoji] || 0) + 1; });
    return counts;
  }

  function renderReactions(el, reactions) {
    el.dataset.reactionsJson = JSON.stringify(reactions);
    const row = el.querySelector('[data-reactions]');
    if (!row) return;
    const counts = reactionCounts(reactions);
    row.dataset.counts = JSON.stringify(counts);
    row.innerHTML = Object.entries(counts).map(([emoji, n]) =>
      `<span class="rounded bg-white/10 px-1 text-[10px]">${escapeHtml(emoji)}${n > 1 ? ' ' + n : ''}</span>`
    ).join('');
    row.classList.toggle('hidden', Object.keys(counts).length === 0);
  }

  function applyReaction(el, userId, emoji, action) {
    let reactions = [];
    try { reactions = JSON.parse(el.dataset.reactionsJson || '[]'); } catch (e) { /* ignore */ }
    // One reaction per user: adding replaces any earlier emoji.
    reactions = reactions.filter(r => !(r.user_id === userId && (action === 'add' || r.emoji === emoji)));
    if (action === 'add') reactions.push({ emoji, user_id: userId });
    renderReactions(el, reactions);
  }

  function toggleReaction(el, emoji) {
    let reactions = [];
    try { reactions = JSON.parse(el.dataset.reactionsJson || '[]'); } catch (e) { /* ignore */ }
    const existing = reactions.find(r => r.emoji === emoji && r.user_id === currentUserId);
    const action = existing ? 'remove' : 'add';
    api('/api/messages/reactions', { message_id: el.dataset.messageId, emoji, action })
      .then(res => {
        if (!res.ok) { window.alert(res.error || 'Reaction failed'); return; }
        applyReaction(el, currentUserId, emoji, action);
      })
      .catch(() => {});
  }

  // ---- event handlers ----
  function onMessageNew(data) {
    const isMine = renderMessage(data);
    if (isConversationPage && data.conversation_id === conversationId && !isMine) {
      clearTimeout(readTimer);
      readTimer = setTimeout(() => {
        api('/api/messages/read', { conversation_id: conversationId, message_id: data.message_id }).catch(() => {});
        refreshBadge();
      }, 300);
    } else {
      refreshBadge();
    }
    if (data.sender_id === currentUserId) clearReplyTarget();
  }

  function onMessageAck(data) {
    renderMessage(data);
    clearReplyTarget();
    if (!data.delivered_at) statusLabel(data.message_id, 'Sent');
  }

  function onMessageDelivered(data) {
    statusLabel(data.message_id, 'Delivered');
  }

  function onMessageEdit(data) {
    const el = document.querySelector(`[data-message-id="${data.message_id}"]`);
    if (el) applyEdit(el, data.content, data.edited_at);
  }

  function onMessageDeleted(data) {
    const el = document.querySelector(`[data-message-id="${data.message_id}"]`);
    if (el) markDeleted(el);
  }

  function onMessageReaction(data) {
    const el = document.querySelector(`[data-message-id="${data.message_id}"]`);
    if (el) applyReaction(el, data.user_id, data.emoji, data.action);
  }

  function onMessageRead(data) {
    const el = document.querySelector(`[data-message-id="${data.message_id}"] [data-status]`);
    if (el) el.textContent = 'Seen';
  }

  function onTyping(data) {
    if (!isConversationPage || data.conversation_id !== conversationId || data.user_id !== otherId) return;
    const indicator = document.getElementById('typing-indicator');
    if (!indicator) return;
    if (data.typing) {
      indicator.textContent = otherName + ' is typing…';
      indicator.classList.remove('hidden');
      clearTimeout(remoteTypingTimer);
      remoteTypingTimer = setTimeout(() => { indicator.classList.add('hidden'); }, REMOTE_TYPING_TIMEOUT);
    } else {
      clearTimeout(remoteTypingTimer);
      indicator.classList.add('hidden');
    }
  }

  function onPresenceChange(data) {
    // Presence is per-user, so every dot for that user on any page updates —
    // members, friends, inbox and the open conversation.
    const dots = document.querySelectorAll(`[data-presence-dot][data-presence-user-id="${data.user_id}"]`);
    if (!dots.length) return;
    dots.forEach(dot => {
      dot.style.background = data.online ? '#22c55e' : '#6b7280';
      dot.title = data.online ? 'Online' : 'Offline';
      const row = dot.closest('.flex');
      const label = row ? row.querySelector('[data-presence-label]') : null;
      if (label) {
        label.textContent = data.online ? 'Active now' : 'Offline';
        label.className = 'ml-1 text-xs ' + (data.online ? 'text-green-400' : 'text-gray-500');
      }
    });
  }

  function onNotificationNew(data) {
    const update = (sel, val) => {
      const badge = document.querySelector(sel);
      if (badge) { badge.textContent = val; badge.style.display = val > 0 ? '' : 'none'; }
    };
    update('[data-badge="messages"]', data.unread_messages || 0);
    update('[data-badge="notifications"]', data.unread_notifications || 0);

    // Browser notification when the tab is not focused.
    if (document.hidden && ('Notification' in window) && Notification.permission === 'granted') {
      try {
        new Notification('New message', { body: data.unread_messages > 0 ? 'You have a new message' : 'Update' });
      } catch (e) { /* some browsers require a service worker; ignore */ }
    }
  }

  // ---- badge ----
  function refreshBadge() {
    fetch('/notifications/unread/', { credentials: 'same-origin' })
      .then(r => r.json())
      .then(data => {
        if (typeof data.unread_messages === 'number') {
          const badge = document.querySelector('[data-badge="messages"]');
          if (badge) { badge.textContent = data.unread_messages; badge.style.display = data.unread_messages > 0 ? '' : 'none'; }
        }
      })
      .catch(() => {});
  }

  // ---- typing ----
  function sendTyping(typing) {
    const now = Date.now();
    if (typing && now - lastTypingSent < TYPING_THROTTLE_MS) return;
    if (typing) lastTypingSent = now;
    api('/api/messages/typing', { conversation_id: conversationId, typing }).catch(() => {});
  }

  function stopTyping() {
    clearTimeout(typingStopTimer);
    if (localTyping && isConversationPage) {
      sendTyping(false);
      localTyping = false;
    }
  }

  // ---- composer ----
  function setupComposer() {
    const form = document.getElementById('composer');
    const input = document.getElementById('composer-input');
    if (!form || !input || !root) return;

    input.addEventListener('input', () => {
      if (!input.value.trim()) { stopTyping(); return; }
      const now = Date.now();
      if (!localTyping) {
        lastTypingSent = 0;      // a fresh typing start is always sent
        sendTyping(true);
        localTyping = true;
      } else if (now - lastTypingSent >= TYPING_THROTTLE_MS) {
        sendTyping(true);        // keep the other side's indicator alive while typing continuously
      }
      clearTimeout(typingStopTimer);
      typingStopTimer = setTimeout(stopTyping, TYPING_STOP_DELAY);
    });
    input.addEventListener('blur', stopTyping);

    form.addEventListener('submit', (e) => {
      e.preventDefault();
      const content = input.value.trim();
      stopTyping();
      if (!content) return;

      const replyBox = document.getElementById('reply-box');
      const replyTo = replyBox && replyBox.dataset.replyTo ? replyBox.dataset.replyTo : null;
      const clientMsgId = `${Date.now()}-${Math.random().toString(36).slice(2)}`;

      if ('Notification' in window && Notification.permission === 'default') {
        Notification.requestPermission().catch(() => {});
      }

      // Send via the API. If the session is expired (401) fall back to the
      // no-JS form so the message is not lost.
      api('/api/messages/send', {
        conversation_id: conversationId, content, client_msg_id: clientMsgId, reply_to_message_id: replyTo,
      }).then(res => {
        if (!res.ok) window.alert(res.error || 'Could not send message.');
      }).catch(() => {
        form.submit();
      });
      input.value = '';
      clearReplyTarget();
      refreshBadge();
    });
  }

  // ---- public API ----
  window.ChatSSE = {
    connect,
    sendTyping,
    isConnected: () => !!(es && es.readyState === EventSource.OPEN),
  };

  // ---- boot ----
  // The SSE stream is per-user, not per-conversation: open it on every page so
  // presence and unread badges stay live, not only while the inbox is open.
  setTimeout(() => {
    if (window.location.pathname.startsWith('/messages/')) {
      // Seed dedupe from server-rendered messages so sync/replay never duplicates them.
      document.querySelectorAll('#messages-container [data-message-id]').forEach(el => {
        renderedMessageIds.add(el.dataset.messageId);
      });
      setupScrollBehaviour();
      setupHistoryLoader();
      setupDelegation();
      if (isConversationPage) setupComposer();
    }
    connect();
  }, 100);
})();
