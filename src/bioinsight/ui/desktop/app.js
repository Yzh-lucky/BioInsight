const API_BASE = '';
const TASK_IN_FLIGHT = new Set(['queued', 'running']);

const state = {
  sessionId: null,
  activeTab: 'evidence',
  sessions: [],
  historyLoading: false,
  historyError: null,
  historyRequestId: 0,
  pendingDeleteSessionId: null,
  deleteConfirmReturnFocus: null,
  historyMenu: null,
  drafts: {},
  // sessionId -> 会话视图；每个会话的任务状态、消息、事件流彼此独立
  buckets: new Map(),
};

function createBucket(sessionId) {
  return {
    sessionId,
    messages: [],
    latestPayload: null,
    taskId: null,
    taskState: null,
    trace: null,
    status: null,
    taskTitleText: null,
    unread: false,
    stream: null,
  };
}

function bucketFor(sessionId) {
  if (!sessionId) return null;
  let bucket = state.buckets.get(sessionId);
  if (!bucket) {
    bucket = createBucket(sessionId);
    state.buckets.set(sessionId, bucket);
  }
  return bucket;
}

function activeBucket() {
  return bucketFor(state.sessionId);
}

function activeMessages() {
  return activeBucket()?.messages || [];
}

function activePayload() {
  return activeBucket()?.latestPayload || null;
}

function activeTaskId() {
  return activeBucket()?.taskId || null;
}

function activeTaskState() {
  return activeBucket()?.taskState || null;
}

function activeTrace() {
  return activeBucket()?.trace || null;
}

function isSessionBusy(bucket) {
  return Boolean(bucket && TASK_IN_FLIGHT.has(bucket.status));
}

function isActiveBusy() {
  return isSessionBusy(activeBucket());
}

const els = {
  appWindow: document.getElementById('appWindow'),
  workspace: document.getElementById('workspace'),
  newSessionButton: document.getElementById('newSessionButton'),
  menuNewSession: document.getElementById('menuNewSession'),
  menuCopySession: document.getElementById('menuCopySession'),
  menuToggleLeft: document.getElementById('menuToggleLeft'),
  menuToggleRight: document.getElementById('menuToggleRight'),
  menuFocusInput: document.getElementById('menuFocusInput'),
  menuToggleTransparency: document.getElementById('menuToggleTransparency'),
  transparencyState: document.getElementById('transparencyState'),
  sessionTitle: document.getElementById('sessionTitle'),
  sessionMeta: document.getElementById('sessionMeta'),
  messageList: document.getElementById('messageList'),
  conversationScroll: document.getElementById('conversationScroll'),
  scrollBottomButton: document.getElementById('scrollBottomButton'),
  centerPane: document.querySelector('.center-pane'),
  messageRail: document.getElementById('messageRail'),
  railPreview: document.getElementById('railPreview'),
  railPreviewUser: document.getElementById('railPreviewUser'),
  railPreviewTitle: document.getElementById('railPreviewTitle'),
  railPreviewSummary: document.getElementById('railPreviewSummary'),
  composer: document.getElementById('composer'),
  promptInput: document.getElementById('promptInput'),
  sendButton: document.getElementById('sendButton'),
  contextTags: document.getElementById('contextTags'),
  composerHint: document.getElementById('composerHint'),
  evidenceTab: document.getElementById('evidenceTab'),
  traceTab: document.getElementById('traceTab'),
  evidenceTabCount: document.getElementById('evidenceTabCount'),
  traceTabCount: document.getElementById('traceTabCount'),
  panelEvidence: document.getElementById('panel-evidence'),
  panelTrace: document.getElementById('panel-trace'),
  evidenceInspector: document.getElementById('evidenceInspector'),
  traceInspector: document.getElementById('traceInspector'),
  traceButton: document.getElementById('loadTraceButton'),
  collapseLeft: document.getElementById('collapseLeft'),
  restoreLeft: document.getElementById('restoreLeft'),
  collapseRight: document.getElementById('collapseRight'),
  restoreRight: document.getElementById('restoreRight'),
  toast: document.getElementById('toast'),
  historyList: document.getElementById('sessionHistory'),
  historyCount: document.getElementById('historyCount'),
  deleteConfirmModal: document.getElementById('deleteConfirmModal'),
  deleteConfirmMessage: document.getElementById('deleteConfirmMessage'),
  cancelDeleteButton: document.getElementById('cancelDeleteButton'),
  confirmDeleteButton: document.getElementById('confirmDeleteButton'),
  windowMinimize: document.getElementById('windowMinimize'),
  windowMaximize: document.getElementById('windowMaximize'),
  windowClose: document.getElementById('windowClose'),
};

// 历史会话列表是可滚动容器，会把行内浮层裁掉，删除菜单改为挂到此处用视口坐标定位
const historyMenuLayer = document.createElement('div');
historyMenuLayer.className = 'history-menu-layer';
historyMenuLayer.hidden = true;
document.body.appendChild(historyMenuLayer);

class ApiError extends Error {
  constructor(code, message, retryable = false, status = 0) {
    super(message);
    this.name = 'ApiError';
    this.code = code;
    this.retryable = retryable;
    this.status = status;
  }
}

function escapeHtml(value) {
  return String(value ?? '')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;')
    .replaceAll("'", '&#039;');
}

function safeUrl(value) {
  try {
    const url = new URL(String(value || ''), window.location.origin);
    return ['http:', 'https:'].includes(url.protocol) ? url.href : '';
  } catch {
    return '';
  }
}

function shortId(value, length = 10) {
  const text = String(value || '—');
  return text.length > length ? `${text.slice(0, length)}…` : text;
}

function currentLocale() {
  return window.i18n ? window.i18n.getLocale() : 'zh-CN';
}

function formatTime(value) {
  if (!value) return tr('app.time.unknown');
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  return new Intl.DateTimeFormat(currentLocale(), {
    year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit',
    hour12: false,
  }).format(date);
}

function escapeAttribute(value) {
  return escapeHtml(value).replaceAll('`', '&#096;');
}

async function requestJSON(path, options = {}) {
  let response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      ...options,
      headers: {
        Accept: 'application/json',
        ...(options.body ? { 'Content-Type': 'application/json' } : {}),
        ...(options.headers || {}),
      },
    });
  } catch (error) {
    throw new ApiError('NETWORK_ERROR', tr('app.toast.network', { message: error.message }), true, 0);
  }
  let payload = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }
  if (!response.ok) {
    const detail = payload?.error || {};
    throw new ApiError(
      detail.code || `HTTP_${response.status}`,
      detail.message || tr('app.toast.requestFailed', { status: response.status }),
      Boolean(detail.retryable),
      response.status,
    );
  }
  return payload;
}

function showToast(message) {
  els.toast.textContent = message;
  els.toast.classList.add('visible');
  clearTimeout(showToast.timer);
  showToast.timer = setTimeout(() => els.toast.classList.remove('visible'), 2400);
}

async function copyText(text, label) {
  if (!text) {
    showToast(tr('app.copy.unavailable', { label }));
    return;
  }
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    const area = document.createElement('textarea');
    area.value = text;
    area.style.position = 'fixed';
    area.style.opacity = '0';
    document.body.appendChild(area);
    area.select();
    document.execCommand('copy');
    area.remove();
  }
  showToast(tr('app.copy.copied', { label }));
}

function updateSessionUi() {
  if (!state.sessionId) {
    els.sessionTitle.textContent = tr('app.session.establishing');
    els.sessionMeta.textContent = tr('app.session.connecting');
    return;
  }
  const bucket = activeBucket();
  const summary = state.sessions.find((item) => item.session_id === state.sessionId);
  const title = bucket?.taskTitleText
    || summary?.title
    || (bucket?.taskId ? tr('app.session.established') : tr('app.session.newTaskTitle'));
  els.sessionTitle.textContent = title;
  const status = bucket?.status;
  // 任务状态已在任务标题处展示，会话卡片只保留进行中的即时状态，避免重复「已完成」
  const activeStatus = ['created', 'queued', 'running', 'waiting_for_clarification'].includes(status);
  if (bucket?.taskId && activeStatus) {
    els.sessionMeta.textContent = taskBadgeLabel(status) || tr('app.session.processing');
  } else if (summary?.message_count) {
    els.sessionMeta.textContent = tr('app.session.messages', { count: summary.message_count });
  } else if (bucket?.taskId) {
    els.sessionMeta.textContent = tr('app.session.followUp');
  } else {
    els.sessionMeta.textContent = tr('app.session.waitingFirst');
  }
}


function formatHistoryTime(value) {
  if (!value) return tr('app.time.unknown');
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return String(value);
  const locale = currentLocale();
  const now = new Date();
  const sameDay = date.toDateString() === now.toDateString();
  if (sameDay) {
    return new Intl.DateTimeFormat(locale, { hour: '2-digit', minute: '2-digit', hour12: false }).format(date);
  }
  if (date.getFullYear() === now.getFullYear()) {
    return new Intl.DateTimeFormat(locale, { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }).format(date);
  }
  return new Intl.DateTimeFormat(locale, { year: 'numeric', month: '2-digit', day: '2-digit' }).format(date);
}

function historyAnswerStatus(task) {
  if (!task) return null;
  if (task.status === 'failed') return 'failed';
  if (task.status === 'waiting_for_clarification') return null;
  return (task.evidence?.length || task.artifacts?.length) ? 'complete' : 'no_evidence';
}

function historyPayloadFromTask(task, message) {
  return {
    task_id: task?.task_id || message?.task_id || '',
    status: task?.status || 'completed',
    answer: message?.content || null,
    answer_status: historyAnswerStatus(task),
    citations: [],
    evidence: task?.evidence || [],
    artifacts: task?.artifacts || [],
    errors: [],
    clarification_needed: task?.pending_clarification || null,
  };
}

function historyMessagesFromDetail(detail) {
  const tasks = Array.isArray(detail?.tasks) ? detail.tasks : [];
  const tasksById = new Map(tasks.map((task) => [task.task_id, task]));
  return (detail?.messages || []).map((message) => {
    const task = tasksById.get(message.task_id);
    if (message.role === 'assistant') {
      return {
        role: 'assistant',
        payload: historyPayloadFromTask(task, message),
        taskId: message.task_id || task?.task_id || '',
        completedAt: message.created_at,
      };
    }
    return {
      role: message.role,
      content: message.content,
      taskId: message.task_id || null,
    };
  });
}

function hydrateBucketFromDetail(detail) {
  const tasks = Array.isArray(detail?.tasks) ? detail.tasks : [];
  const messages = historyMessagesFromDetail(detail);
  const latestTask = tasks.length ? tasks[tasks.length - 1] : null;
  const latestAssistant = [...messages].reverse().find((message) => message.role === 'assistant');
  const bucket = bucketFor(detail.session_id);
  bucket.messages = messages;
  bucket.taskState = latestTask;
  bucket.taskId = latestTask?.task_id || latestAssistant?.taskId || null;
  bucket.latestPayload = latestAssistant?.payload || null;
  bucket.trace = null;
  bucket.taskTitleText = detail.title || null;
  bucket.status = latestTask?.status || null;
  bucket.unread = false;
  return bucket;
}

// 切换会话只换视图，不动任何会话自己的任务与事件流
function showSession(sessionId) {
  state.sessionId = sessionId;
  const bucket = bucketFor(sessionId);
  if (bucket) bucket.unread = false;
  updateSessionUi();
  renderMessages();
  renderInspector();
  if (bucket?.trace) renderTrace();
  else renderTraceEmpty();
  updateContextAndStatus();
  setInspectorTab('evidence');
  syncComposerLock();
  renderSessionHistory();
}

// 侧栏状态条：本地任务状态优先，其次是服务端记录的最近任务
function sessionIndicator(session) {
  const bucket = state.buckets.get(session.session_id);
  const status = bucket?.status || null;
  if (status === 'queued') return 'is-queued';
  if (status === 'running' || status === 'created') return 'is-running';
  if (status === 'failed') return 'is-failed';
  if (status === 'waiting_for_clarification') return 'is-waiting';
  if (bucket?.unread) return 'is-unread';
  if (!bucket && TASK_IN_FLIGHT.has(session.latest_task_status)) return 'is-running';
  return '';
}

function refreshSessionIndicator(sessionId) {
  const session = state.sessions.find((item) => item.session_id === sessionId);
  const row = session
    ? els.historyList?.querySelector(`[data-session-row="${sessionId}"]`)
    : null;
  const bar = row?.querySelector('.session-state');
  if (!session || !bar) {
    renderSessionHistory();
    return;
  }
  const indicator = sessionIndicator(session);
  bar.className = indicator ? `session-state ${indicator}` : 'session-state';
}

function renderSessionHistory() {
  if (!els.historyList) return;
  detachHistoryMenu();
  const sessions = Array.isArray(state.sessions) ? state.sessions : [];
  els.historyCount.textContent = String(sessions.length);
  if (state.historyLoading && !sessions.length) {
    els.historyList.innerHTML = `<div class="history-empty history-loading">${escapeHtml(tr('app.history.loading'))}</div>`;
    return;
  }
  if (state.historyError && !sessions.length) {
    els.historyList.innerHTML = `
      <div class="history-empty history-error">
        <strong>${escapeHtml(tr('app.history.failed'))}</strong>
        <span>${escapeHtml(state.historyError.message || tr('app.history.unavailable'))}</span>
        <button class="history-retry" type="button" data-history-action="retry">${escapeHtml(tr('app.history.retry'))}</button>
      </div>`;
    return;
  }
  if (!sessions.length) {
    els.historyList.innerHTML = `<div class="history-empty">${escapeHtml(tr('app.history.empty'))}</div>`;
    return;
  }
  els.historyList.innerHTML = sessions.map((session) => {
    const active = session.session_id === state.sessionId;
    const count = Number(session.message_count || 0);
    const meta = `${formatHistoryTime(session.updated_at)} · ${tr('app.history.count', { count })}`;
    const disabled = state.historyLoading ? ' disabled' : '';
    const indicator = sessionIndicator(session);
    return `
      <div class="session-row history-row${active ? ' active' : ''}" data-history-row data-session-row="${escapeAttribute(session.session_id)}">
        <button class="history-open" type="button" data-session-id="${escapeAttribute(session.session_id)}"${active ? ' aria-current="page"' : ''}${disabled}>
          <span class="session-state${indicator ? ` ${indicator}` : ''}"></span>
          <span class="session-copy">
            <span class="session-title">${escapeHtml(session.title || tr('app.session.newTaskTitle'))}</span>
            <span class="session-meta">${escapeHtml(meta)}</span>
          </span>
        </button>
        <details class="history-more">
          <summary aria-label="${escapeAttribute(tr('app.history.more'))}" title="${escapeAttribute(tr('app.history.more'))}"${state.historyLoading ? ' aria-disabled="true"' : ''}>
            <svg class="icon"><use href="#i-more"></use></svg>
          </summary>
          <div class="history-menu-popover glass-grain">
            <button class="history-menu-action" type="button" data-rename-session-id="${escapeAttribute(session.session_id)}"${disabled}>${escapeHtml(tr('app.history.rename'))}</button>
            <button class="history-menu-action" type="button" data-copy-task-id="${escapeAttribute(session.latest_task_id || '')}"${session.latest_task_id && !state.historyLoading ? '' : ' disabled'}>${escapeHtml(tr('app.history.copyTaskId'))}</button>
            <button class="history-menu-action history-delete" type="button" aria-label="${escapeAttribute(tr('app.history.deleteSession'))}" data-delete-session-id="${escapeAttribute(session.session_id)}"${disabled}>${escapeHtml(tr('app.history.delete'))}</button>
          </div>
        </details>
      </div>
      ${renderSessionRename(session)}`;
  }).join('');
}

function renderSessionRename(session) {
  const id = escapeAttribute(session.session_id);
  return `
    <div class="session-rename" data-rename-panel="${id}" hidden>
      <textarea class="session-rename-input" rows="1" maxlength="120" spellcheck="false"
        placeholder="${escapeAttribute(tr('app.history.renamePlaceholder'))}"
        aria-label="${escapeAttribute(tr('app.history.rename'))}" data-rename-input="${id}">${escapeHtml(session.title || '')}</textarea>
      <div class="session-rename-actions">
        <button class="session-rename-btn" type="button" data-rename-cancel="${id}">${escapeHtml(tr('app.history.renameCancel'))}</button>
        <button class="session-rename-btn is-primary" type="button" data-rename-commit="${id}">${escapeHtml(tr('app.history.renameConfirm'))}</button>
      </div>
    </div>`;
}

// 输入框随内容长高，1 行起步、3 行封顶，超出后框内滚动
const RENAME_INPUT_MIN = 32;
const RENAME_INPUT_MAX = 68;

function autoGrowRenameInput(input) {
  input.style.height = 'auto';
  const next = Math.min(Math.max(input.scrollHeight + 2, RENAME_INPUT_MIN), RENAME_INPUT_MAX);
  input.style.height = `${next}px`;
}

function syncRenameActions(panel) {
  const input = panel?.querySelector('.session-rename-input');
  const commit = panel?.querySelector('[data-rename-commit]');
  if (!input || !commit) return;
  commit.disabled = !input.value.trim();
}

function openSessionRename(sessionId) {
  const panel = document.querySelector(`[data-rename-panel="${sessionId}"]`);
  if (!panel) return;
  closeHistoryMenus();
  panel.hidden = false;
  const input = panel.querySelector('.session-rename-input');
  if (input) {
    input.value = state.sessions?.find((item) => item.session_id === sessionId)?.title || '';
    autoGrowRenameInput(input);
    syncRenameActions(panel);
    input.focus();
    input.select();
  }
}

function closeSessionRename(sessionId) {
  const panel = document.querySelector(`[data-rename-panel="${sessionId}"]`);
  if (panel) panel.hidden = true;
}

async function commitSessionRename(sessionId) {
  const panel = document.querySelector(`[data-rename-panel="${sessionId}"]`);
  const input = panel?.querySelector('.session-rename-input');
  const title = (input?.value || '').trim();
  if (!input) return;
  const commit = panel?.querySelector('[data-rename-commit]');
  if (!title) {
    input.focus();
    return;
  }
  input.disabled = true;
  if (commit) commit.disabled = true;
  try {
    const saved = await requestJSON(`/sessions/${sessionId}`, {
      method: 'PATCH',
      body: JSON.stringify({ title }),
    });
    const target = state.sessions?.find((item) => item.session_id === sessionId);
    if (target) target.title = saved.title || title;
    // 会话视图里缓存了任务标题，重命名后要一起更新
    const bucket = state.buckets.get(sessionId);
    if (bucket) bucket.taskTitleText = saved.title || title;
    renderSessionHistory();
    updateSessionUi();
    showToast(tr('app.history.renamed'));
  } catch (error) {
    input.disabled = false;
    if (commit) commit.disabled = false;
    input.focus();
    showToast(error.message || tr('app.history.renameFailed'));
  }
}

function closeHistoryMenus() {
  document.querySelectorAll('.history-more[open]').forEach((menu) => menu.removeAttribute('open'));
  detachHistoryMenu();
}

function detachHistoryMenu() {
  const active = state.historyMenu;
  if (!active) return;
  state.historyMenu = null;
  const { menu, popover } = active;
  popover.classList.remove('history-menu-portaled');
  popover.removeAttribute('style');
  if (menu.isConnected) menu.appendChild(popover);
  if (!historyMenuLayer.childElementCount) historyMenuLayer.hidden = true;
}

function attachHistoryMenu(menu) {
  const popover = menu.querySelector('.history-menu-popover');
  const summary = menu.querySelector('summary');
  if (!popover || !summary) return;
  detachHistoryMenu();
  historyMenuLayer.hidden = false;
  historyMenuLayer.appendChild(popover);
  popover.classList.add('history-menu-portaled');
  const anchor = summary.getBoundingClientRect();
  const width = popover.offsetWidth;
  const height = popover.offsetHeight;
  const gap = 4;
  const margin = 8;
  // 视口内定位：优先向下展开，底部放不下就翻到上方，最后夹紧到可视区域
  let top = anchor.bottom + gap;
  if (top + height > window.innerHeight - margin) top = anchor.top - gap - height;
  top = Math.max(margin, Math.min(top, window.innerHeight - margin - height));
  const left = Math.min(Math.max(margin, anchor.right - width), window.innerWidth - margin - width);
  popover.style.top = `${Math.round(top)}px`;
  popover.style.left = `${Math.round(left)}px`;
  state.historyMenu = { menu, popover };
}

function openDeleteConfirm(sessionId) {
  if (!sessionId || state.historyLoading) return;
  const session = state.sessions.find((item) => item.session_id === sessionId);
  const title = session?.title || tr('app.session.untitled');
  state.pendingDeleteSessionId = sessionId;
  state.deleteConfirmReturnFocus = document.activeElement;
  closeHistoryMenus();
  els.deleteConfirmMessage.textContent = tr('app.delete.message', { title });
  els.deleteConfirmModal.hidden = false;
  requestAnimationFrame(() => els.cancelDeleteButton.focus());
}

function closeDeleteConfirm({ restoreFocus = true } = {}) {
  if (els.deleteConfirmModal.hidden) return;
  els.deleteConfirmModal.hidden = true;
  state.pendingDeleteSessionId = null;
  const target = state.deleteConfirmReturnFocus;
  state.deleteConfirmReturnFocus = null;
  if (restoreFocus && target instanceof HTMLElement) target.focus();
}

async function confirmDeleteSession() {
  const sessionId = state.pendingDeleteSessionId;
  if (!sessionId) return;
  closeDeleteConfirm({ restoreFocus: false });
  await deleteSession(sessionId);
}

async function deleteSession(sessionId) {
  if (!sessionId || state.historyLoading) return;
  closeHistoryMenus();
  const bucket = state.buckets.get(sessionId);
  if (bucket && isSessionBusy(bucket)) await cancelTask(bucket.taskId);
  closeTaskStream(bucket);
  state.buckets.delete(sessionId);
  state.historyLoading = true;
  renderSessionHistory();
  try {
    await requestJSON(`/sessions/${encodeURIComponent(sessionId)}`, { method: 'DELETE' });
    const wasCurrent = state.sessionId === sessionId;
    const loaded = await loadSessions({ quiet: true });
    if (!loaded) throw state.historyError || new ApiError('HISTORY_RELOAD_FAILED', tr('app.history.reloadFailed'), true);
    if (wasCurrent) {
      if (state.sessions.length) {
        const opened = await openSession(state.sessions[0].session_id, { quiet: true });
        if (!opened) throw state.historyError || new ApiError('SESSION_LOAD_FAILED', tr('app.history.reopenFailed'), true);
      } else {
        await createSession({ quiet: true });
        if (!state.sessionId) throw new ApiError('SESSION_CREATE_FAILED', tr('app.history.recreateFailed'), true);
      }
    }
    delete state.drafts[sessionId];
    showToast(tr('app.history.deleted'));
  } catch (error) {
    showToast(tr('app.history.deleteFailed', {
      code: error.code || 'ERROR',
      message: error.message || tr('app.history.retryHint'),
    }));
  } finally {
    state.historyLoading = false;
    renderSessionHistory();
  }
}


async function loadSessions({ quiet = true } = {}) {
  state.historyLoading = true;
  state.historyError = null;
  renderSessionHistory();
  try {
    const payload = await requestJSON('/sessions');
    state.sessions = Array.isArray(payload?.sessions) ? payload.sessions : [];
    return true;
  } catch (error) {
    state.historyError = error;
    if (!quiet) showToast(tr('app.history.loadFailed', { code: error.code || 'ERROR' }));
    return false;
  } finally {
    state.historyLoading = false;
    renderSessionHistory();
  }
}

async function openSession(sessionId, { quiet = false } = {}) {
  if (!sessionId) return false;
  saveComposerDraft(state.sessionId);
  const cached = state.buckets.get(sessionId);
  // 已经打开过的会话直接用本地视图，切回来不会把正在跑的回答刷掉
  if (cached && (cached.messages.length || cached.taskId)) {
    showSession(sessionId);
    restoreComposerDraft(sessionId);
    if (!quiet) showToast(tr('app.history.switched'));
    return true;
  }
  const requestId = ++state.historyRequestId;
  state.historyLoading = true;
  state.historyError = null;
  renderSessionHistory();
  try {
    const detail = await requestJSON(`/sessions/${encodeURIComponent(sessionId)}`);
    if (requestId !== state.historyRequestId) return false;
    hydrateBucketFromDetail(detail);
    resumeBucketTask(detail.session_id);
    showSession(detail.session_id);
    restoreComposerDraft(detail.session_id);
    if (!quiet) showToast(tr('app.history.switched'));
    return true;
  } catch (error) {
    if (requestId === state.historyRequestId) {
      state.historyError = error;
      if (!quiet) showToast(tr('app.history.openFailed', { code: error.code || 'ERROR' }));
    }
    return false;
  } finally {
    if (requestId === state.historyRequestId) {
      state.historyLoading = false;
      renderSessionHistory();
    }
  }
}


// 输入框随内容增高；超过 8 行后固定高度，改为框内滚动
function syncComposerHeight() {
  const input = els.promptInput;
  const maxHeight = parseFloat(getComputedStyle(input).maxHeight) || 0;
  input.style.height = 'auto';
  const contentHeight = input.scrollHeight;
  const clamped = maxHeight ? Math.min(contentHeight, maxHeight) : contentHeight;
  input.style.height = `${clamped}px`;
  input.style.overflowY = maxHeight && contentHeight > maxHeight ? 'auto' : 'hidden';
}

function syncSendButtonState() {
  syncComposerHeight();
  const ready = !isActiveBusy() && Boolean(state.sessionId) && Boolean(els.promptInput.value.trim());
  els.sendButton.disabled = !ready;
  // 空输入/无会话/发送中显示静默态，有内容时才点亮为主色
  els.sendButton.classList.toggle('is-ready', ready);
}

// 输入区只跟随「当前会话」：别的会话正在执行不影响这里继续提问，也不影响切换
function syncComposerLock() {
  const busy = isActiveBusy();
  els.composer.classList.toggle('is-busy', busy);
  els.promptInput.disabled = busy || !state.sessionId;
  els.composerHint.textContent = busy ? tr('app.composer.busy') : tr('app.composer.hint');
  syncSendButtonState();
}

// 语言切换后重建所有由 JS 渲染的文案，静态节点由 i18n.apply 处理
function relocalizeApp() {
  const scroll = els.conversationScroll;
  const previousTop = scroll ? scroll.scrollTop : 0;
  updateSessionUi();
  renderSessionHistory();
  renderMessages();
  renderInspector();
  if (activeTrace()) renderTrace();
  else renderTraceEmpty();
  updateContextAndStatus();
  syncComposerLock();
  if (scroll) requestAnimationFrame(() => { scroll.scrollTop = previousTop; });
}

function setInspectorTab(tab) {
  state.activeTab = tab;
  [els.evidenceTab, els.traceTab].forEach((button) => {
    const active = button.dataset.tab === tab;
    button.classList.toggle('active', active);
    button.setAttribute('aria-selected', String(active));
  });
  els.panelEvidence.hidden = tab !== 'evidence';
  els.panelTrace.hidden = tab !== 'trace';
}

function syncComposerScroll() {
  // 先按内容重算高度，再把滚动位置钉到底部露出最新一行
  syncComposerHeight();
  els.promptInput.scrollTop = els.promptInput.scrollHeight;
}

// 按会话隔离未发送的输入草稿：切换会话前存、切换后取
function saveComposerDraft(sessionId) {
  if (!sessionId) return;
  state.drafts[sessionId] = els.promptInput.value;
}

function restoreComposerDraft(sessionId) {
  els.promptInput.value = (sessionId && state.drafts[sessionId]) || '';
  syncComposerScroll();
  syncSendButtonState();
}

function positionMenuPopover(menu) {
  const popover = menu.querySelector('.menu-popover');
  if (!popover) return;
  const rect = menu.getBoundingClientRect();
  const popoverWidth = popover.offsetWidth || 240;
  const viewportWidth = window.innerWidth;
  // 默认左对齐 summary，留出视口右侧空间
  let left = rect.left;
  if (left + popoverWidth > viewportWidth - 8) {
    left = Math.max(8, viewportWidth - popoverWidth - 8);
  }
  popover.style.top = `${rect.bottom + 8}px`;
  popover.style.left = `${left}px`;
}

function closeMenus() {
  document.querySelectorAll('.menu-dropdown[open]').forEach((menu) => menu.removeAttribute('open'));
  document.querySelectorAll('.menu-dropdown').forEach((menu) => {
    delete menu.dataset.hoverOpened;
  });
}

function setupMenus() {
  document.querySelectorAll('.menu-dropdown').forEach((menu) => {
    const summary = menu.querySelector('summary');
    // 接管 details 的默认切换，便于配合悬停联动
    summary.addEventListener('click', (event) => {
      event.preventDefault();
      const hoverOpened = menu.dataset.hoverOpened === '1';
      delete menu.dataset.hoverOpened;
      if (hoverOpened) return;
      const wasOpen = menu.hasAttribute('open');
      closeMenus();
      closeHistoryMenus();
      if (!wasOpen) {
        menu.setAttribute('open', '');
        positionMenuPopover(menu);
      }
    });
    // 已有菜单展开时，滑到相邻菜单直接切换
    summary.addEventListener('pointerenter', () => {
      if (menu.hasAttribute('open') || !document.querySelector('.menu-dropdown[open]')) return;
      closeMenus();
      menu.setAttribute('open', '');
      menu.dataset.hoverOpened = '1';
      positionMenuPopover(menu);
    });
  });
  // 窗口尺寸变化时重新定位已打开的菜单
  window.addEventListener('resize', () => {
    document.querySelectorAll('.menu-dropdown[open]').forEach(positionMenuPopover);
  });
}

function setupDesktopChrome() {
  const bridge = window.bioinsightDesktop;
  if (!bridge) return;
  document.body.classList.add('is-desktop');
  let maximized = false;
  const controls = [
    [els.windowMinimize, () => bridge.minimize(), 'app.window.minimize'],
    [els.windowMaximize, () => bridge.toggleMaximize(), 'app.window.maximize'],
    [els.windowClose, () => bridge.close(), 'app.window.close'],
  ];
  for (const [button, action, labelKey] of controls) {
    if (!button) continue;
    button.disabled = false;
    button.removeAttribute('title');
    button.setAttribute('aria-label', tr(labelKey));
    button.addEventListener('click', action);
  }
  const syncMaximizeLabel = () => {
    if (!els.windowMaximize) return;
    els.windowMaximize.setAttribute('aria-label', tr(maximized ? 'app.window.restore' : 'app.window.maximize'));
  };
  if (typeof bridge.onMaximizedChange === 'function') {
    bridge.onMaximizedChange((next) => {
      maximized = Boolean(next);
      syncMaximizeLabel();
    });
  }
  document.addEventListener('localechange', syncMaximizeLabel);
}

async function init() {
  setupDesktopChrome();
  if (window.RippleButton) {
    window.RippleButton.init('.command-button, .send-button, .prompt-shortcut, .trace-action, .download-button');
  }
  setupGlassSurfaces();
  bindEvents();
  setupOnboarding();
  renderWelcome();
  syncMessageRail();
  layoutScrollBottomButton();
  if (window.ResizeObserver && els.centerPane) {
    new ResizeObserver(() => {
      syncMessageRail();
      layoutScrollBottomButton();
    }).observe(els.centerPane);
  }
  renderInspectorEmpty();
  renderTraceEmpty();
  try {
    await requestJSON('/health');
    await maybeShowOnboarding();
    const historyLoaded = await loadSessions({ quiet: true });
    if (!historyLoaded) throw state.historyError || new ApiError('HISTORY_LOAD_FAILED', tr('app.history.loadFailedInit'), true);
    if (state.sessions.length) {
      const opened = await openSession(state.sessions[0].session_id, { quiet: true });
      if (!opened) throw state.historyError || new ApiError('SESSION_LOAD_FAILED', tr('app.history.openFailedInit'), true);
    } else {
      await createSession({ quiet: true });
      if (!state.sessionId) return;
    }
    renderSessionHistory();
    els.promptInput.focus();
  } catch (error) {
    renderServiceError(error);
    syncComposerLock();
  }
}

const TASK_BADGES = {
  created: ['app.task.created', 'info', 'i-info'],
  queued: ['app.task.queued', 'info', 'i-clock'],
  running: ['app.task.running', 'info', 'i-clock'],
  waiting_for_clarification: ['app.task.waiting_clarification', 'warning', 'i-alert'],
  completed: ['app.task.completed', 'success', 'i-check'],
  failed: ['app.task.failed', 'warning', 'i-alert'],
  cancelled: ['app.task.cancelled', 'warning', 'i-alert'],
};

const ANSWER_BADGES = {
  complete: ['app.answer.complete', 'success', 'i-check'],
  partial: ['app.answer.partial', 'warning', 'i-alert'],
  failed: ['app.answer.failed', 'warning', 'i-alert'],
  no_evidence: ['app.answer.no_evidence', 'warning', 'i-info'],
};

const ANSWER_STATUS_KEYS = {
  complete: 'app.answerStatus.complete',
  partial: 'app.answerStatus.partial',
  failed: 'app.answerStatus.failed',
  no_evidence: 'app.answerStatus.no_evidence',
};

function taskBadgeLabel(value) {
  const entry = TASK_BADGES[value];
  return entry ? tr(entry[0]) : '';
}

function answerStatusLabel(value) {
  return ANSWER_STATUS_KEYS[value] ? tr(ANSWER_STATUS_KEYS[value]) : '—';
}

function badge(label, tone, iconName) {
  return `<span class="badge ${tone}"><svg class="icon"><use href="#${iconName}"></use></svg>${escapeHtml(label)}</span>`;
}

function statusBadges(payload) {
  const task = TASK_BADGES[payload?.status] || TASK_BADGES.completed;
  const answer = ANSWER_BADGES[payload?.answer_status];
  return [
    badge(tr(task[0]), task[1], task[2]),
    answer ? badge(tr(answer[0]), answer[1], answer[2]) : '',
  ].join('');
}

function inlineMarkdown(text) {
  let html = escapeHtml(text);
  html = html.replace(/`([^`]+)`/g, '<code>$1</code>');
  html = html.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  html = html.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, (match, label, url) => {
    const safe = safeUrl(url);
    return safe
      ? `<a href="${escapeAttribute(safe)}" target="_blank" rel="noopener noreferrer">${label}</a>`
      : label;
  });
  html = html.replace(/(^|[\s(])(https?:\/\/[^\s<)]+)/g, (match, prefix, url) => {
    const safe = safeUrl(url);
    return safe
      ? `${prefix}<a href="${escapeAttribute(safe)}" target="_blank" rel="noopener noreferrer">${url}</a>`
      : match;
  });
  return html;
}

function renderMarkdown(text, taskId, citations = []) {
  const value = String(text || '').trim();
  if (!value) return '';
  const lines = value.split(/\r?\n/);
  const blocks = [];
  let paragraph = [];
  let list = [];
  let ordered = false;

  const flushParagraph = () => {
    if (!paragraph.length) return;
    blocks.push(`<p>${paragraph.map(inlineMarkdown).join('<br>')}</p>`);
    paragraph = [];
  };
  const flushList = () => {
    if (!list.length) return;
    const tag = ordered ? 'ol' : 'ul';
    blocks.push(`<${tag}>${list.map((item) => `<li>${inlineMarkdown(item)}</li>`).join('')}</${tag}>`);
    list = [];
  };

  for (const line of lines) {
    const trimmed = line.trim();
    if (!trimmed) {
      flushParagraph();
      flushList();
      continue;
    }
    const bullet = trimmed.match(/^[-*]\s+(.+)$/);
    const numbered = trimmed.match(/^\d+\.\s+(.+)$/);
    if (bullet || numbered) {
      flushParagraph();
      const nextOrdered = Boolean(numbered);
      if (list.length && ordered !== nextOrdered) flushList();
      ordered = nextOrdered;
      list.push((bullet || numbered)[1]);
      continue;
    }
    flushList();
    paragraph.push(trimmed);
  }
  flushParagraph();
  flushList();

  let html = blocks.join('');
  if (citations.length && taskId) {
    html = html.replace(/\[(\d+)\]/g, (match, indexText) => {
      const index = Number(indexText) - 1;
      const citation = citations[index];
      if (!citation?.key) return match;
      const target = evidenceDomId(taskId, citation.key);
      return `<button class="citation-link" type="button" data-evidence-target="${escapeAttribute(target)}" aria-label="${escapeAttribute(tr('app.citations.view', { index: indexText }))}">${indexText}</button>`;
    });
  }
  return html;
}

function renderWelcome() {
  const prompts = [1, 2, 3].map((index) => `
        <button class="welcome-prompt" type="button" data-prompt-key="app.welcome.p${index}.prompt"><strong>${escapeHtml(tr(`app.welcome.p${index}.title`))}</strong><span>${escapeHtml(tr(`app.welcome.p${index}.note`))}</span></button>`).join('');
  els.messageList.innerHTML = `
    <section class="welcome-state">
      <div class="welcome-copy">
        <span class="welcome-mark"><img class="brand-mark" src="assets/brand-mark.png" alt="" aria-hidden="true"></span>
        <h2>${escapeHtml(tr('app.welcome.title'))}</h2>
        <p>${escapeHtml(tr('app.welcome.body'))}</p>
        <div class="welcome-tags">
          <span class="welcome-tag primary">${escapeHtml(tr('app.welcome.tag1'))}</span>
          <span class="welcome-tag">RefSeq accession</span>
          <span class="welcome-tag">${escapeHtml(tr('app.welcome.tag3'))}</span>
          <span class="welcome-tag">${escapeHtml(tr('app.welcome.tag4'))}</span>
        </div>
      </div>
      <div class="welcome-prompts">
        <h3>${escapeHtml(tr('app.welcome.prompts'))}</h3>
        ${prompts}
      </div>
    </section>`;
}

function renderServiceError(error) {
  const code = error?.code || 'NETWORK_ERROR';
  const message = error?.message || tr('app.service.unavailable');
  els.messageList.innerHTML = `
    <section class="service-state">
      <div class="service-state-card">
        <h2>${escapeHtml(tr('app.service.title'))}</h2>
        <p><code>${escapeHtml(code)}</code>：${escapeHtml(message)}</p>
        <p>${escapeHtml(tr('app.service.body'))}</p>
        <button class="command-button" id="retryConnection" type="button" style="margin-top:14px">${escapeHtml(tr('app.service.retry'))}</button>
      </div>
    </section>`;
}

function renderMessages() {
  hideScrollBottomButton();
  const messages = activeMessages();
  if (!messages.length) {
    renderWelcome();
    syncMessageRail();
    syncConversationFade();
    return;
  }
  els.messageList.innerHTML = messages.map((message, index) => {
    if (message.role === 'user') {
      return `
        <section class="turn user-turn" data-message-index="${index}">
          <div class="user-prompt">
            <p>${escapeHtml(message.content)}</p>
          </div>
        </section>`;
    }
    if (message.loading) {
      return `
        <section class="turn assistant-turn" data-message-index="${index}">
          <article class="assistant-report">
            <header class="assistant-report-head">
              <div class="assistant-identity">
                <span class="assistant-mark"><img class="brand-mark" src="assets/brand-mark.png" alt="" aria-hidden="true"></span>
                <div><strong>BioInsight</strong><span>${escapeHtml(tr('app.message.retrieving'))}</span></div>
              </div>
              <span class="paper-meta">${escapeHtml(message.startedAt ? formatTime(message.startedAt) : '')}</span>
            </header>
            <div class="assistant-report-body">
              <div class="loading-lines" aria-label="${escapeAttribute(tr('app.message.loading'))}"><div class="loading-line"></div><div class="loading-line"></div><div class="loading-line"></div></div>
            </div>
          </article>
        </section>`;
    }
    return renderAssistantReport(message, index);
  }).join('');
  requestAnimationFrame(() => {
    els.conversationScroll.scrollTop = els.conversationScroll.scrollHeight;
    syncConversationFade();
  });
  syncMessageRail();
}

function renderAssistantReport(message, index) {
  const payload = message.payload || {};
  const taskId = String(message.taskId || payload.task_id || '');
  const identitySubtitle = payload.status === 'failed'
    ? tr('app.message.errorAdvice')
    : payload.status === 'waiting_for_clarification'
      ? tr('app.message.needsInfo')
      : tr('app.message.basedOnEvidence');
  const notices = [];
  if (payload.clarification_needed) {
    notices.push(`<div class="notice warning"><svg class="icon"><use href="#i-alert"></use></svg><span>${escapeHtml(payload.clarification_needed)}</span></div>`);
  }
  for (const error of payload.errors || []) {
    const suffix = error.retryable ? tr('app.message.retryable') : '';
    notices.push(`<div class="notice error"><svg class="icon"><use href="#i-alert"></use></svg><span>[${escapeHtml(error.code || 'ERROR')}] ${escapeHtml(error.message || tr('app.message.unknownError'))}${suffix}</span></div>`);
  }
  if (!payload.answer && payload.status === 'failed' && !(payload.errors || []).length) {
    notices.push(`<div class="notice error"><svg class="icon"><use href="#i-alert"></use></svg><span>${escapeHtml(tr('app.message.noAnswer'))}</span></div>`);
  }
  const answer = renderMarkdown(payload.answer, taskId, payload.citations || []);
  return `
    <section class="turn assistant-turn" data-message-index="${index}">
      <article class="assistant-report">
        <header class="assistant-report-head">
          <div class="assistant-identity">
            <span class="assistant-mark"><img class="brand-mark" src="assets/brand-mark.png" alt="" aria-hidden="true"></span>
            <div><strong>BioInsight</strong><span>${escapeHtml(identitySubtitle)}</span></div>
          </div>
          <div class="paper-meta">
            <span>${escapeHtml(message.completedAt ? formatTime(message.completedAt) : '')}</span>
          </div>
        </header>
        <div class="assistant-report-body">
          <div class="task-badges" style="margin-bottom:10px">${statusBadges(payload)}</div>
          ${notices.join('')}
          ${answer ? `<div class="answer-markdown">${answer}</div>` : ''}
          ${renderCitationRow(payload.citations || [])}
          ${renderArticles(payload, taskId)}
          ${renderArtifacts(payload, taskId)}
        </div>
      </article>
    </section>`;
}

/* 消息刻度轨：一条用户消息一个刻度，悬停预览，点击平滑定位 */
const RAIL_TICK_WIDTH = 26;
const RAIL_TICK_BASE_SCALE = 8 / RAIL_TICK_WIDTH;
const RAIL_SCALES = [1, 20 / RAIL_TICK_WIDTH, 14 / RAIL_TICK_WIDTH, 10 / RAIL_TICK_WIDTH];
const railState = {
  height: 0,
  ticks: [],
  hoverIndex: -1,
  pendingHoverIndex: -1,
  currentIndex: -1,
  previewIndex: -1,
  sessionId: undefined,
  suppressPreview: false,
  scrollFrame: 0,
  hoverFrame: 0,
  scrollAnimationFrame: 0,
  lastJumpIndex: -1,
  // 点击刻度定位后，暂时锁定该刻度为当前刻度，避免居中显示导致高亮落到上一条
  pinnedIndex: -1,
  pinnedScrollTop: 0,
};
const reducedMotionQuery = window.matchMedia?.('(prefers-reduced-motion: reduce)');

function railMessages() {
  // 只有用户发送的消息对应刻度，助手回答不单独占用刻度
  return activeMessages().filter((message) => message.role === 'user');
}

function layoutMessageRail() {
  if (!els.messageRail || !els.centerPane || !els.conversationScroll) return;
  const paneRect = els.centerPane.getBoundingClientRect();
  const scrollRect = els.conversationScroll.getBoundingClientRect();
  const top = Math.max(0, Math.round(scrollRect.top - paneRect.top + 16));
  const height = Math.max(0, Math.round(scrollRect.height - 32));
  railState.height = height;
  els.messageRail.style.top = `${top}px`;
  els.messageRail.style.height = `${height}px`;
  // 对话面板居中后，刻度轨改用面板左边缘定位，保持面板内 16px 内距
  els.messageRail.style.left = `${Math.round(scrollRect.left - paneRect.left + 16)}px`;
  if (railState.previewIndex >= 0) positionRailPreview(railState.previewIndex);
}

function layoutScrollBottomButton() {
  if (!els.scrollBottomButton || !els.centerPane || !els.conversationScroll) return;
  const paneRect = els.centerPane.getBoundingClientRect();
  const scrollRect = els.conversationScroll.getBoundingClientRect();
  const gap = Math.max(12, Math.round(paneRect.bottom - scrollRect.bottom + 12));
  els.scrollBottomButton.style.bottom = `${gap}px`;
}

function hideScrollBottomButton() {
  els.scrollBottomButton?.classList.remove('visible');
}

function syncScrollBottomButton() {
  const container = els.conversationScroll;
  if (!container || !els.scrollBottomButton) return;
  const distance = container.scrollHeight - container.scrollTop - container.clientHeight;
  els.scrollBottomButton.classList.toggle('visible', distance > 24);
}

/* 顶部渐隐层只在内容真的滚出视口后出现，停在顶部时内容保持完全清晰 */
function syncConversationFade() {
  const container = els.conversationScroll;
  if (!container || !els.centerPane) return;
  els.centerPane.classList.toggle('is-scrolled', container.scrollTop > 8);
}

function railSpacing(count) {
  if (count <= 1) return 12;
  const fit = (railState.height - 2) / (count - 1);
  return Math.max(6, Math.min(12, fit));
}

function railTickTop(index, count, spacing) {
  const stackHeight = (count - 1) * spacing + 2;
  // 刻度未占满轨道时整体垂直居中；占满后以最新刻度为准向上溢出
  const offset = stackHeight <= railState.height
    ? (railState.height - stackHeight) / 2
    : railState.height - stackHeight;
  return offset + index * spacing;
}

function syncMessageRail() {
  if (!els.messageRail) return;
  layoutMessageRail();
  const count = railMessages().length;
  const previousCount = railState.ticks.length;
  const animate = railState.sessionId === state.sessionId;
  railState.sessionId = state.sessionId;

  if (!animate) {
    els.messageRail.textContent = '';
    railState.ticks = [];
    railState.currentIndex = -1;
    railState.hoverIndex = -1;
    railState.previewIndex = -1;
    railState.lastJumpIndex = -1;
    railState.pinnedIndex = -1;
  }

  // 刻度数量变化（新增消息或切换会话）后，不再保留上一次点击的锁定
  if (count !== previousCount) railState.pinnedIndex = -1;

  while (railState.ticks.length > count) {
    const tick = railState.ticks.pop();
    if (animate) {
      tick.style.setProperty('--rail-scale', '0');
      tick.style.opacity = '0';
      window.setTimeout(() => tick.remove(), 190);
    } else {
      tick.remove();
    }
  }

  const entering = [];
  while (railState.ticks.length < count) {
    const tick = document.createElement('span');
    tick.className = 'message-rail-tick';
    if (animate) {
      tick.style.setProperty('--rail-scale', '0');
      tick.style.opacity = '0';
    }
    els.messageRail.appendChild(tick);
    railState.ticks.push(tick);
    entering.push(tick);
  }

  const spacing = railSpacing(count);
  railState.ticks.forEach((tick, index) => {
    tick.dataset.railIndex = String(index);
    tick.style.setProperty('--rail-y', `${railTickTop(index, count, spacing)}px`);
    if (!entering.includes(tick)) {
      tick.style.setProperty('--rail-scale', String(RAIL_TICK_BASE_SCALE));
    }
  });

  if (entering.length) {
    requestAnimationFrame(() => {
      entering.forEach((tick) => {
        tick.style.setProperty('--rail-scale', String(RAIL_TICK_BASE_SCALE));
        tick.style.opacity = '1';
        window.setTimeout(() => {
          tick.style.opacity = '';
        }, 220);
      });
    });
  }

  if (count === 0) {
    railState.currentIndex = -1;
    hideRailPreview();
    return;
  }

  if (railState.hoverIndex >= count) railState.hoverIndex = -1;
  if (railState.hoverIndex >= 0) applyRailHover(railState.hoverIndex);
  updateCurrentRailTick();
}

function updateCurrentRailTick() {
  if (!railState.ticks.length) {
    railState.currentIndex = -1;
    return;
  }
  const container = els.conversationScroll;
  let tickIndex = -1;
  if (railState.pinnedIndex >= 0) {
    // 刚通过刻度定位：以被点击的刻度为准，保证与定位到的对话一致
    tickIndex = Math.min(railState.pinnedIndex, railState.ticks.length - 1);
  } else {
    const turns = container.querySelectorAll('.turn[data-message-index]');
    const messages = activeMessages();
    const topEdge = container.getBoundingClientRect().top + 8;
    let messageIndex = 0;
    turns.forEach((turn) => {
      if (turn.getBoundingClientRect().top <= topEdge) {
        messageIndex = Number(turn.dataset.messageIndex);
      }
    });
    for (let i = 0; i <= messageIndex && i < messages.length; i += 1) {
      if (messages[i].role === 'user') tickIndex += 1;
    }
    if (tickIndex < 0) tickIndex = 0;
    if (tickIndex >= railState.ticks.length) tickIndex = railState.ticks.length - 1;
  }
  if (tickIndex === railState.currentIndex) return;
  railState.currentIndex = tickIndex;
  railState.ticks.forEach((tick, index) => {
    tick.classList.toggle('is-current', index === tickIndex);
  });
}

function hitRailTick(localX, localY) {
  const count = railState.ticks.length;
  if (!count || !els.messageRail) return -1;
  const railWidth = els.messageRail.getBoundingClientRect().width;
  if (localX < -2 || localX > railWidth + 4) return -1;

  const spacing = railSpacing(count);
  // 不要求命中 8×2 px 的可见线条；按相邻刻度的一半间距命中，消除点击死区
  const tolerance = Math.max(3, Math.min(8, spacing / 2));
  let nearest = -1;
  let nearestDistance = Infinity;
  for (let i = 0; i < count; i += 1) {
    const top = railTickTop(i, count, spacing) + 1;
    const distance = Math.abs(localY - top);
    if (distance <= tolerance && distance < nearestDistance) {
      nearest = i;
      nearestDistance = distance;
    }
  }
  return nearest;
}

function applyRailHover(hoverIndex) {
  railState.hoverIndex = hoverIndex;
  railState.ticks.forEach((tick, index) => {
    const distance = Math.abs(index - hoverIndex);
    const scale = RAIL_SCALES[distance] ?? RAIL_TICK_BASE_SCALE;
    tick.style.setProperty('--rail-scale', String(scale));
    tick.style.backgroundColor = distance === 0
      ? 'var(--rail-tick-hover)'
      : distance === 1
        ? 'var(--rail-tick-near)'
        : distance === 2
          ? 'var(--rail-tick-mid)'
          : '';
  });
}

function scheduleRailHover(hoverIndex) {
  railState.pendingHoverIndex = hoverIndex;
  if (railState.hoverFrame) return;
  railState.hoverFrame = requestAnimationFrame(() => {
    railState.hoverFrame = 0;
    const next = railState.pendingHoverIndex;
    railState.pendingHoverIndex = -1;
    if (next >= 0) applyRailHover(next);
  });
}

function resetRailHover() {
  if (railState.hoverFrame) {
    cancelAnimationFrame(railState.hoverFrame);
    railState.hoverFrame = 0;
  }
  railState.pendingHoverIndex = -1;
  railState.hoverIndex = -1;
  railState.ticks.forEach((tick) => {
    tick.style.setProperty('--rail-scale', String(RAIL_TICK_BASE_SCALE));
    tick.style.backgroundColor = '';
  });
  hideRailPreview();
}

function stripRailMarkdown(text) {
  return String(text || '')
    .replace(/\[([^\]]+)\]\([^)]+\)/g, '$1')
    .replace(/[#>*_`]/g, '')
    .replace(/\s+/g, ' ')
    .trim();
}

function railPreviewData(tickIndex) {
  const messages = activeMessages();
  const users = railMessages();
  const message = users[tickIndex];
  const userText = message?.content || '';
  // 刻度只对应用户消息，预览里补充该轮之后的助手回答
  let assistant = null;
  const start = messages.indexOf(message);
  if (start >= 0) {
    for (let i = start + 1; i < messages.length; i += 1) {
      const candidate = messages[i];
      if (candidate.role === 'user') break;
      if (candidate.role === 'assistant' && !candidate.loading) {
        assistant = candidate;
        break;
      }
    }
  }
  const answer = assistant?.payload?.answer || '';
  const lines = String(answer).split('\n').map((line) => stripRailMarkdown(line)).filter(Boolean);
  const title = lines[0] || (assistant ? tr('app.rail.savedAnswer') : tr('app.rail.waitingAnswer'));
  let summary = lines.slice(1).join(' ');
  if (!summary) {
    summary = assistant
      ? (assistant.payload?.answer_status
        ? tr('app.rail.completeness', { status: answerStatusLabel(assistant.payload.answer_status) })
        : tr('app.rail.noMore'))
      : tr('app.rail.promptHint');
  }
  return {
    user: userText.trim() || tr('app.rail.emptyUser'),
    title,
    summary,
  };
}

function positionRailPreview(tickIndex) {
  if (!els.railPreview || !els.centerPane || !els.messageRail || !els.conversationScroll) return;
  const paneRect = els.centerPane.getBoundingClientRect();
  const scrollRect = els.conversationScroll.getBoundingClientRect();
  const railRect = els.messageRail.getBoundingClientRect();
  const count = railState.ticks.length;
  if (!count) return;

  const height = 168;
  const spacing = railSpacing(count);
  const tickCenter = railRect.top + railTickTop(tickIndex, count, spacing) + 1;
  const minTop = scrollRect.top + 8;
  const maxTop = scrollRect.bottom - height - 8;
  let top = tickCenter - height / 2;
  top = maxTop <= minTop ? minTop : Math.max(minTop, Math.min(top, maxTop));

  const width = Math.max(220, Math.min(420, paneRect.width - 64));
  const maxLeft = paneRect.right - width - 12;
  const left = Math.max(paneRect.left + 8, Math.min(railRect.right + 12, maxLeft));
  els.railPreview.style.left = `${left}px`;
  els.railPreview.style.top = `${top}px`;
  els.railPreview.style.width = `${width}px`;
}

function showRailPreview(tickIndex) {
  if (!els.railPreview) return;
  if (tickIndex !== railState.previewIndex) {
    const data = railPreviewData(tickIndex);
    els.railPreviewUser.textContent = data.user;
    els.railPreviewTitle.textContent = data.title;
    els.railPreviewSummary.textContent = data.summary;
    railState.previewIndex = tickIndex;
  }
  positionRailPreview(tickIndex);
  els.railPreview.classList.add('visible');
}

function hideRailPreview() {
  if (!els.railPreview) return;
  railState.previewIndex = -1;
  els.railPreview.classList.remove('visible');
}

function easeOutCubic(progress) {
  return 1 - (1 - progress) ** 3;
}

function cancelRailScroll() {
  if (!railState.scrollAnimationFrame) return;
  cancelAnimationFrame(railState.scrollAnimationFrame);
  railState.scrollAnimationFrame = 0;
}

function railScrollTo(target) {
  const container = els.conversationScroll;
  if (!container) return;
  const maxScroll = Math.max(0, container.scrollHeight - container.clientHeight);
  const destination = Math.max(0, Math.min(target, maxScroll));
  cancelRailScroll();
  if (reducedMotionQuery?.matches) {
    container.scrollTop = destination;
    updateCurrentRailTick();
    return;
  }
  const start = container.scrollTop;
  const distance = destination - start;
  if (Math.abs(distance) < 2) {
    container.scrollTop = destination;
    updateCurrentRailTick();
    return;
  }
  const duration = Math.min(420, Math.max(220, Math.abs(distance) * 0.45));
  const startedAt = performance.now();
  const step = (now) => {
    const progress = Math.min(1, (now - startedAt) / duration);
    container.scrollTop = start + distance * easeOutCubic(progress);
    if (progress < 1) {
      railState.scrollAnimationFrame = requestAnimationFrame(step);
    } else {
      railState.scrollAnimationFrame = 0;
      updateCurrentRailTick();
    }
  };
  railState.scrollAnimationFrame = requestAnimationFrame(step);
}

function railJumpTo(tickIndex) {
  const users = railMessages();
  const message = users[tickIndex];
  if (!message) return;
  const messageIndex = activeMessages().indexOf(message);
  if (messageIndex < 0) return;
  const turn = els.conversationScroll.querySelector(`.turn[data-message-index="${messageIndex}"]`);
  if (!turn) return;
  const container = els.conversationScroll;
  const targetNode = turn.querySelector('.user-prompt') || turn;
  const containerRect = container.getBoundingClientRect();
  const targetRect = targetNode.getBoundingClientRect();
  const desiredTop = Math.max(16, (container.clientHeight - targetRect.height) / 2);
  const target = container.scrollTop + (targetRect.top - containerRect.top) - desiredTop;
  const maxScroll = Math.max(0, container.scrollHeight - container.clientHeight);

  railState.pinnedIndex = tickIndex;
  railState.pinnedScrollTop = Math.max(0, Math.min(target, maxScroll));
  railScrollTo(target);
  targetNode.classList.remove('rail-flash');
  void targetNode.offsetWidth;
  targetNode.classList.add('rail-flash');
  window.setTimeout(() => targetNode.classList.remove('rail-flash'), 1300);
  hideRailPreview();
  railState.suppressPreview = true;
  railState.lastJumpIndex = tickIndex;
}

function evidenceDomId(taskId, key) {
  return `evidence-${taskId}-${key}`;
}

function flattenEvidence(payload) {
  const values = [];
  for (const item of payload?.evidence || []) {
    const data = item?.data;
    const origin = {
      originTaskId: item?.origin_task_id || null,
      retrievedAt: item?.retrieved_at || null,
    };
    if (Array.isArray(data)) {
      values.push(
        ...data
          .filter((value) => value && typeof value === 'object')
          .map((value) => ({ ...value, ...origin })),
      );
    } else if (data && typeof data === 'object') {
      values.push({ ...data, ...origin });
    }
  }
  return values;
}

function evidenceOriginLabel(article, taskId) {
  if (!article.originTaskId) return null;
  if (!taskId || article.originTaskId === taskId) {
    return { text: tr('app.evidence.currentTurn'), inherited: false };
  }
  return {
    text: tr('app.evidence.inherited', { time: formatTime(article.retrievedAt) }),
    inherited: true,
  };
}

function citationForArticle(citations, article) {
  return (citations || []).find((citation) => citation.pmid && citation.pmid === article.pmid);
}

function citationForArtifact(citations, artifact) {
  return (citations || []).find((citation) => citation.accession && citation.accession === artifact.accession);
}

function renderCitationRow(citations) {
  if (!citations.length) return '';
  const items = citations.slice(0, 6).map((citation) => {
    const identifier = citation.accession || citation.pmid || citation.identifier || tr('app.source.unknown');
    return `<span class="inline-source"><span class="status-dot"></span>${escapeHtml(identifier)} · ${escapeHtml(citation.source || tr('app.source.unknown'))}</span>`;
  }).join('');
  return `<div class="inline-citation-row"><strong>${escapeHtml(tr('app.citations.inline'))}</strong>${items}</div>`;
}

function renderArticles(payload, taskId) {
  const articles = flattenEvidence(payload).filter((item) => item.pmid && item.title);
  if (!articles.length) return '';
  const rows = articles.map((article, index) => {
    const citation = citationForArticle(payload.citations || [], article);
    const domId = citation?.key ? evidenceDomId(taskId, citation.key) : `article-${taskId}-${index}`;
    const sourceUrl = safeUrl(article.source_url);
    const abstract = String(article.abstract || '').trim();
    const abstractAvailable = Boolean(article.abstract_available) && Boolean(abstract);
    const origin = evidenceOriginLabel(article, taskId);
    const originChip = origin
      ? `<span class="record-origin${origin.inherited ? ' is-inherited' : ''}">${escapeHtml(origin.text)}</span>`
      : '';
    const publicationTypes = Array.isArray(article.publication_types)
      ? article.publication_types.filter((value) => typeof value === 'string' && value.trim()).slice(0, 3)
      : [];
    return `
      <li class="record-row" id="${escapeAttribute(domId)}">
        <span class="record-index">${index + 1}</span>
        <div class="record-content">
          <div class="record-topline"><span class="source-label">PubMed</span><span class="record-ident">PMID ${escapeHtml(article.pmid)}</span>${originChip}</div>
          <h4 class="record-title">${escapeHtml(article.title)}</h4>
          <div class="record-meta">
            ${article.journal ? `<span>${escapeHtml(article.journal)}</span><span>·</span>` : ''}
            ${article.publication_date ? `<span>${escapeHtml(article.publication_date)}</span><span>·</span>` : ''}
            ${publicationTypes.map((type) => `<span class="record-pubtype">${escapeHtml(type)}</span>`).join('')}
            ${article.doi ? `<span class="mono">DOI ${escapeHtml(article.doi)}</span><span>·</span>` : ''}
            <span>${abstractAvailable ? escapeHtml(tr('app.evidence.abstractAvailable')) : escapeHtml(tr('app.evidence.abstractUnavailable'))}</span>
          </div>
          ${abstractAvailable ? `<details class="brief-abstract"><summary>${escapeHtml(tr('app.evidence.viewAbstract'))}</summary><p>${escapeHtml(abstract)}</p></details>` : ''}
        </div>
        <div class="record-actions">
          ${sourceUrl ? `<a class="text-action" href="${escapeAttribute(sourceUrl)}" target="_blank" rel="noopener noreferrer"><svg class="icon"><use href="#i-external"></use></svg>${escapeHtml(tr('app.evidence.openPubMed'))}</a>` : ''}
        </div>
      </li>`;
  }).join('');
  return `
    <section class="results-section">
      <div class="results-title-row"><h3>${escapeHtml(tr('app.evidence.articles'))}</h3><span class="results-count">${escapeHtml(tr('app.evidence.articlesCount', { count: articles.length }))}</span></div>
      <ol class="record-list">${rows}</ol>
    </section>`;
}

function artifactDownloadId(artifact) {
  const rawPath = String(artifact?.artifact_path || '');
  const parts = rawPath.split(/[\\/]+/).filter(Boolean);
  const index = parts.lastIndexOf('artifacts');
  if (index >= 0 && index < parts.length - 1) return parts.slice(index + 1).join('/');
  return `sequences/${String(artifact?.accession || 'sequence.fasta')}.fasta`;
}

function renderArtifacts(payload, taskId) {
  const artifacts = payload?.artifacts || [];
  if (!artifacts.length) return '';
  const rows = artifacts.map((artifact, index) => {
    const citation = citationForArtifact(payload.citations || [], artifact);
    const domId = citation?.key ? evidenceDomId(taskId, citation.key) : `artifact-${taskId}-${index}`;
    const sourceUrl = safeUrl(artifact.source_url);
    const sequenceType = String(artifact.sequence_type || 'cdna').toLowerCase() === 'cdna' ? 'cDNA' : String(artifact.sequence_type || '—').toUpperCase();
    const length = Number.isFinite(Number(artifact.length)) ? `${Number(artifact.length).toLocaleString('en-US')} bp` : '—';
    const checksum = String(artifact.checksum || '');
    const checksumShort = checksum.length > 18 ? `${checksum.slice(0, 18)}…` : checksum || tr('app.evidence.missing');
    const artifactId = artifactDownloadId(artifact);
    const filename = String(artifact.artifact_path || `${artifact.accession || 'sequence'}.fasta`).split(/[\\/]/).pop();
    return `
      <div class="artifact-row" id="${escapeAttribute(domId)}">
        <div class="artifact-title-row">
          <div class="artifact-name"><span class="accession">${escapeHtml(artifact.accession || tr('app.evidence.unknownSequence'))}</span><span class="artifact-tag">${escapeHtml(sequenceType)}</span></div>
          <button class="download-button" type="button" data-artifact-id="${escapeAttribute(artifactId)}" data-artifact-name="${escapeAttribute(filename)}"><svg class="icon"><use href="#i-download"></use></svg><span class="ripple-text">${escapeHtml(tr('app.evidence.download'))}</span></button>
        </div>
        <div class="artifact-inline-meta">
          <span><b>${escapeHtml(tr('app.evidence.species'))}</b> ${escapeHtml(artifact.species || '—')}</span>
          <span><b>${escapeHtml(tr('app.evidence.type'))}</b> ${escapeHtml(sequenceType)}</span>
          <span><b>${escapeHtml(tr('app.evidence.length'))}</b> ${escapeHtml(length)}</span>
          <span><b>${escapeHtml(tr('app.evidence.checksum'))}</b> ${escapeHtml(checksumShort)}</span>
        </div>
        <div class="provenance-line">
          <span>${escapeHtml(tr('app.evidence.provenance', { time: formatTime(artifact.retrieved_at) }))}</span>
          ${sourceUrl ? `<a href="${escapeAttribute(sourceUrl)}" target="_blank" rel="noopener noreferrer">${escapeHtml(tr('app.evidence.viewSource'))}</a>` : ''}
        </div>
      </div>`;
  }).join('');
  return `
    <section class="results-section">
      <div class="results-title-row"><h3>${escapeHtml(tr('app.evidence.artifactTitle'))}</h3><span class="results-count">${escapeHtml(tr('app.evidence.artifactCount', { count: artifacts.length }))}</span></div>
      ${rows}
    </section>`;
}
function renderInspectorEmpty() {
  els.evidenceTabCount.textContent = '0';
  els.traceTabCount.textContent = '—';
  els.evidenceInspector.innerHTML = `
    <section class="inspector-section">
      <div class="inspector-section-head"><h3>${escapeHtml(tr('app.overview.title'))}</h3><span>${escapeHtml(tr('app.overview.waiting'))}</span></div>
      <div class="inspector-empty"><strong>${escapeHtml(tr('app.overview.waitingTitle'))}</strong>${escapeHtml(tr('app.overview.waitingBody'))}</div>
    </section>
    <details class="inspector-details">
      <summary>${escapeHtml(tr('app.source.policy'))}</summary>
      <ul class="context-list">
        <li><svg class="icon"><use href="#i-check"></use></svg>${escapeHtml(tr('app.source.policy1'))}</li>
        <li><svg class="icon"><use href="#i-check"></use></svg>${escapeHtml(tr('app.source.policy2'))}</li>
        <li><svg class="icon"><use href="#i-shield"></use></svg>${escapeHtml(tr('app.source.policy3'))}</li>
      </ul>
    </details>`;
}

function renderInspector() {
  const payload = activePayload();
  if (!payload) {
    renderInspectorEmpty();
    return;
  }
  const citations = payload.citations || [];
  const articles = flattenEvidence(payload).filter((item) => item.pmid && item.title);
  const artifacts = payload.artifacts || [];
  const task = activeTaskState();
  const taskId = activeTaskId();
  els.evidenceTabCount.textContent = String(citations.length || articles.length + artifacts.length);
  const evidenceItems = citations.map((citation) => {
    const identifier = citation.accession || citation.pmid || citation.identifier || tr('app.source.unknown');
    const target = taskId ? evidenceDomId(taskId, citation.key) : '';
    return `
      <button class="evidence-item" type="button" data-evidence-key="${escapeAttribute(citation.key || '')}" data-evidence-target="${escapeAttribute(target)}">
        <span class="evidence-key">${escapeHtml(citation.key || '—')}</span>
        <span class="evidence-copy">
          <strong>${escapeHtml(identifier)}</strong>
          <span>${escapeHtml(citation.source || tr('app.source.unknown'))}${citation.doi ? ` · DOI ${escapeHtml(citation.doi)}` : ''}<br>${escapeHtml(formatTime(citation.retrieved_at))} · ${escapeHtml(tr('app.source.verified'))}</span>
        </span>
      </button>`;
  }).join('');
  const contextRows = [];
  if (task) {
    if (task.active_gene) contextRows.push(`<li><svg class="icon"><use href="#i-dna"></use></svg>active_gene：${escapeHtml(task.active_gene)}</li>`);
    if (task.species) contextRows.push(`<li><svg class="icon"><use href="#i-user"></use></svg>species：${escapeHtml(task.species)}</li>`);
    if (task.pmids?.length) contextRows.push(`<li><svg class="icon"><use href="#i-book"></use></svg>pmids：${escapeHtml(tr('app.source.pmidRecords', { count: task.pmids.length }))}</li>`);
    if (task.selected_pmid) contextRows.push(`<li><svg class="icon"><use href="#i-check"></use></svg>selected_pmid：${escapeHtml(task.selected_pmid)}</li>`);
    if (task.sequence_accession) contextRows.push(`<li><svg class="icon"><use href="#i-sequence"></use></svg>sequence_accession：${escapeHtml(task.sequence_accession)}</li>`);
  }
  if (!contextRows.length) {
    contextRows.push(`<li><svg class="icon"><use href="#i-info"></use></svg>${escapeHtml(tr('app.source.noEntities'))}</li>`);
  }
  const counts = [];
  if (articles.length) counts.push(tr('app.overview.articles', { count: articles.length }));
  if (artifacts.length) counts.push(tr('app.overview.artifacts', { count: artifacts.length }));
  els.evidenceInspector.innerHTML = `
    <section class="inspector-section">
      <div class="inspector-section-head"><h3>${escapeHtml(tr('app.overview.title'))}</h3><span>${counts.length ? escapeHtml(counts.join(' · ')) : escapeHtml(tr('app.overview.none'))}</span></div>
      <ul class="context-list">${contextRows.join('')}</ul>
    </section>
    <section class="inspector-section">
      <div class="inspector-section-head"><h3>${escapeHtml(tr('app.citations.title'))}</h3><span>${citations.length ? escapeHtml(tr('app.citations.verifiedCount', { count: citations.length })) : ''}</span></div>
      ${evidenceItems ? `<div class="evidence-group">${evidenceItems}</div>` : `<div class="inspector-empty"><strong>${escapeHtml(tr('app.citations.emptyTitle'))}</strong>${escapeHtml(tr('app.citations.emptyBody'))}</div>`}
    </section>
    <details class="inspector-details">
      <summary>${escapeHtml(tr('app.source.verification'))}</summary>
      <ul class="context-list">
        <li><svg class="icon"><use href="#i-check"></use></svg>${escapeHtml(tr('app.source.verified1', { count: citations.length }))}</li>
        <li><svg class="icon"><use href="#i-check"></use></svg>${escapeHtml(tr('app.source.verified2', { count: artifacts.length }))}</li>
        <li><svg class="icon"><use href="#i-shield"></use></svg>${escapeHtml(tr('app.source.verified3'))}</li>
        <li><svg class="icon"><use href="#i-clock"></use></svg>${escapeHtml(tr('app.source.taskId', { id: shortId(taskId || '—', 18) }))}</li>
      </ul>
    </details>`;
}

function traceBadge(label, tone = 'success') {
  return `<span class="badge ${tone}"><svg class="icon"><use href="#i-check"></use></svg>${escapeHtml(label)}</span>`;
}

function setTraceButtonLabel(label) {
  const span = els.traceButton.querySelector('.ripple-text');
  if (span) span.textContent = label;
}

function renderTraceEmpty() {
  els.traceTabCount.textContent = '—';
  els.traceInspector.innerHTML = `
    <section class="inspector-section">
      <div class="inspector-section-head"><h3>${escapeHtml(tr('app.trace.title'))}</h3><span>${escapeHtml(tr('app.trace.readonly'))}</span></div>
      <div class="inspector-empty"><strong>${escapeHtml(tr('app.trace.emptyTitle'))}</strong>${escapeHtml(tr('app.trace.emptyBody'))}</div>
    </section>`;
  els.traceButton.disabled = !activeTaskId();
  setTraceButtonLabel(tr('app.trace.load'));
}

function renderTrace() {
  const trace = activeTrace();
  if (!trace) {
    renderTraceEmpty();
    return;
  }
  const toolCalls = trace.tool_calls || [];
  const usage = trace.llm_usage || [];
  const steps = trace.steps || [];
  const messages = trace.messages || [];
  const totalTokens = usage.reduce((sum, item) => sum + Number(item.total_tokens || 0), 0);
  els.traceTabCount.textContent = String(toolCalls.length || steps.length);
  const roles = {
    user: tr('app.trace.role.user'),
    assistant: tr('app.trace.role.assistant'),
    tool: tr('app.trace.role.tool'),
  };
  const stepRows = steps.length
    ? steps.map((step, index) => `
        <li class="trace-step">
          <span class="trace-mark"><svg class="icon"><use href="#i-check"></use></svg></span>
          <span class="trace-copy"><strong>${escapeHtml(step.step_id || `step-${index + 1}`)}</strong><span>${escapeHtml(step.tool_name || step.description || tr('app.trace.plannedStep'))}</span></span>
          <span class="trace-latency">${escapeHtml(step.status || '')}</span>
        </li>`).join('')
    : `<li class="inspector-empty">${escapeHtml(tr('app.trace.noSteps'))}</li>`;
  const callText = toolCalls.length
    ? toolCalls.map((call) => `${call.tool_name} · ${call.status} · ${Number(call.latency_ms || 0).toFixed(0)} ms${call.retry_count ? ` · retry ${call.retry_count}` : ''}`).join('\n')
    : tr('app.trace.noCalls');
  const usageText = usage.length
    ? usage.map((item) => `${item.model_name || 'model'} · prompt ${item.prompt_tokens || 0} · completion ${item.completion_tokens || 0} · total ${item.total_tokens || 0}`).join('\n')
    : tr('app.trace.noUsage');
  const messageText = messages.length
    ? messages.map((item) => `[${roles[item.role] || item.role}] ${String(item.content || '').slice(0, 160)}`).join('\n')
    : tr('app.trace.noMessages');
  els.traceInspector.innerHTML = `
    <section class="inspector-section">
      <div class="inspector-section-head"><h3>${escapeHtml(tr('app.trace.steps'))}</h3><span>${escapeHtml(taskBadgeLabel(trace.status) || trace.status || tr('app.task.completed'))}</span></div>
      <div style="margin-bottom:8px">${traceBadge(tr('app.trace.callsCount', { count: toolCalls.length }))} ${traceBadge(`${totalTokens.toLocaleString('en-US')} Token`, 'info')}</div>
      <ol class="trace-list">${stepRows}</ol>
    </section>
    <section class="inspector-section">
      <div class="inspector-section-head"><h3>${escapeHtml(tr('app.trace.calls'))}</h3><span>${toolCalls.length}</span></div>
      <div class="trace-block"><pre>${escapeHtml(callText)}</pre></div>
      <div class="trace-block"><h4>${escapeHtml(tr('app.trace.usageTitle'))}</h4><pre>${escapeHtml(usageText)}</pre></div>
      <div class="trace-block"><h4>${escapeHtml(tr('app.trace.messagesTitle'))}</h4><pre>${escapeHtml(messageText)}</pre></div>
    </section>`;
  els.traceButton.disabled = false;
  setTraceButtonLabel(tr('app.trace.refresh'));
}

function updateTaskSummary(bucket, prompt, payload) {
  const target = bucket || activeBucket();
  if (!target) return;
  const text = String(prompt || '').trim();
  if (text) target.taskTitleText = text.length > 28 ? `${text.slice(0, 28)}…` : text;
  if (payload) target.status = payload.status || target.status;
  updateSessionUi();
}

function updateContextAndStatus() {
  const payload = activePayload();
  const citations = payload?.citations || [];
  const articles = payload ? flattenEvidence(payload).filter((item) => item.pmid && item.title) : [];
  const artifacts = payload?.artifacts || [];
  const evidenceTotal = citations.length || articles.length + artifacts.length;
  const tags = [];
  if (articles.length) tags.push(`<span class="attachment-tag"><svg class="icon"><use href="#i-book"></use></svg>${escapeHtml(tr('app.composer.contextArticles', { count: articles.length }))}</span>`);
  if (artifacts.length) tags.push(`<span class="attachment-tag"><svg class="icon"><use href="#i-sequence"></use></svg>${escapeHtml(tr('app.composer.contextArtifacts', { count: artifacts.length }))}</span>`);
  if (!tags.length) tags.push(`<span class="attachment-tag"><svg class="icon"><use href="#i-info"></use></svg>${escapeHtml(tr('app.composer.awaitEvidence'))}</span>`);
  els.contextTags.innerHTML = tags.join('');
  els.evidenceTabCount.textContent = String(citations.length || evidenceTotal);
}

async function createSession({ quiet = false } = {}) {
  saveComposerDraft(state.sessionId);
  try {
    const payload = await requestJSON('/sessions', { method: 'POST' });
    state.buckets.set(payload.session_id, createBucket(payload.session_id));
    showSession(payload.session_id);
    restoreComposerDraft(payload.session_id);
    renderInspectorEmpty();
    await loadSessions({ quiet: true });
    updateSessionUi();
    renderSessionHistory();
    if (!quiet) showToast(tr('app.toast.sessionCreated'));
    els.promptInput.focus();
  } catch (error) {
    renderServiceError(error);
    showToast(tr('app.toast.sessionCreateFailed', { code: error.code || 'ERROR' }));
  }
}


function makeClientMessageId() {
  const random = window.crypto?.randomUUID
    ? window.crypto.randomUUID().slice(0, 8)
    : Math.random().toString(36).slice(2, 10);
  return `${Date.now().toString(36)}-${random}`;
}

function failurePayload(error) {
  return {
    task_id: null,
    status: 'failed',
    answer: null,
    answer_status: 'failed',
    citations: [],
    evidence: [],
    artifacts: [],
    errors: [{
      code: error?.code || 'ERROR',
      message: error?.message || tr('app.message.requestFailed'),
      retryable: Boolean(error?.retryable),
    }],
    clarification_needed: null,
  };
}

async function sendPrompt() {
  const prompt = els.promptInput.value.trim();
  if (!prompt || isActiveBusy()) return;
  if (!state.sessionId) {
    await createSession({ quiet: true });
    if (!state.sessionId) return;
  }
  const sessionId = state.sessionId;
  const bucket = bucketFor(sessionId);
  const startedAt = new Date().toISOString();
  bucket.messages.push({ role: 'user', content: prompt });
  bucket.messages.push({ role: 'assistant', loading: true, startedAt });
  bucket.status = 'queued';
  els.promptInput.value = '';
  delete state.drafts[sessionId];
  syncComposerScroll();
  syncComposerLock();
  renderMessages();
  updateTaskSummary(bucket, prompt);
  renderSessionHistory();
  try {
    const accepted = await requestJSON(`/sessions/${encodeURIComponent(sessionId)}/turns`, {
      method: 'POST',
      body: JSON.stringify({ message: prompt, client_message_id: makeClientMessageId() }),
    });
    // 幂等命中：这个 client_message_id 之前已经跑完，直接拿回结果
    if (accepted && Object.hasOwn(accepted, 'answer')) {
      finishTurn(sessionId, accepted);
      return;
    }
    bucket.taskId = accepted.task_id;
    bucket.status = accepted.status || 'queued';
    updateSessionUi();
    syncComposerLock();
    refreshSessionIndicator(sessionId);
    watchTask(sessionId, accepted.task_id);
  } catch (error) {
    finishTurn(sessionId, failurePayload(error));
  } finally {
    if (state.sessionId === sessionId) els.promptInput.focus();
  }
}

// 任务事件流：先回放再实时，断线由 EventSource 自己带 Last-Event-ID 重连
function watchTask(sessionId, taskId) {
  const bucket = bucketFor(sessionId);
  if (!bucket || !taskId || typeof EventSource === 'undefined') return;
  if (bucket.stream && bucket.stream.taskId === taskId) return;
  closeTaskStream(bucket);
  const source = new EventSource(`/tasks/${encodeURIComponent(taskId)}/events`);
  bucket.stream = { taskId, source };
  const parse = (event) => {
    try { return JSON.parse(event.data); } catch { return null; }
  };
  source.addEventListener('status', (event) => {
    const data = parse(event);
    if (data?.status) applyTaskStatus(sessionId, taskId, data.status);
  });
  source.addEventListener('answer', (event) => {
    const data = parse(event);
    if (data?.data) finishTurn(sessionId, data.data);
  });
  source.addEventListener('error', (event) => {
    // 没有 data 的是传输层错误，交给 EventSource 自动重连
    const data = event?.data ? parse(event) : null;
    if (data) finishTurn(sessionId, failurePayload(data));
  });
  source.addEventListener('done', (event) => {
    const data = parse(event);
    finishTurnIfPending(sessionId, data?.status || 'completed');
    closeTaskStream(bucket);
  });
}

function closeTaskStream(bucket) {
  if (!bucket?.stream) return;
  bucket.stream.source.close();
  bucket.stream = null;
}

function resumeBucketTask(sessionId) {
  const bucket = state.buckets.get(sessionId);
  if (!bucket || !bucket.taskId || !isSessionBusy(bucket)) return;
  if (!bucket.messages.some((message) => message.loading)) {
    bucket.messages.push({ role: 'assistant', loading: true, startedAt: new Date().toISOString() });
  }
  watchTask(sessionId, bucket.taskId);
}

function applyTaskStatus(sessionId, taskId, status) {
  const bucket = bucketFor(sessionId);
  if (!bucket) return;
  bucket.taskId = taskId;
  bucket.status = status;
  refreshSessionIndicator(sessionId);
  if (state.sessionId === sessionId) {
    updateSessionUi();
    syncComposerLock();
  }
}

function finishTurn(sessionId, payload) {
  const bucket = bucketFor(sessionId);
  if (!bucket) return;
  const answer = payload && typeof payload === 'object' ? payload : {};
  bucket.messages = bucket.messages.filter((message) => !message.loading);
  bucket.latestPayload = answer;
  bucket.taskId = answer.task_id || bucket.taskId;
  bucket.status = answer.status || 'completed';
  bucket.messages.push({
    role: 'assistant',
    payload: answer,
    taskId: bucket.taskId || '',
    completedAt: new Date().toISOString(),
  });
  closeTaskStream(bucket);
  if (state.sessionId === sessionId) {
    renderMessages();
    renderInspector();
    renderTraceEmpty();
    updateContextAndStatus();
    if (state.activeTab === 'trace') setInspectorTab('evidence');
    updateSessionUi();
    syncComposerLock();
    els.promptInput.focus();
  } else {
    bucket.unread = true;
    refreshSessionIndicator(sessionId);
  }
  refreshTaskState(sessionId, bucket.taskId);
  loadSessions({ quiet: true });
}

// 事件流结束时兜底：没有 answer 事件（取消/失败/历史任务）也要把占位气泡收掉
function finishTurnIfPending(sessionId, status) {
  const bucket = bucketFor(sessionId);
  if (!bucket) return;
  if (!bucket.messages.some((message) => message.loading)) {
    bucket.status = status;
    refreshSessionIndicator(sessionId);
    if (state.sessionId === sessionId) {
      updateSessionUi();
      syncComposerLock();
    }
    return;
  }
  const cancelled = status === 'cancelled';
  finishTurn(sessionId, {
    task_id: bucket.taskId || '',
    status: 'failed',
    answer: null,
    answer_status: 'failed',
    citations: [],
    evidence: [],
    artifacts: [],
    errors: [{
      code: cancelled ? 'TASK_CANCELLED' : 'TASK_FAILED',
      message: cancelled ? tr('app.task.cancelled') : tr('app.message.requestFailed'),
      retryable: false,
    }],
    clarification_needed: null,
  });
}

async function refreshTaskState(sessionId, taskId) {
  if (!taskId) return;
  try {
    const task = await requestJSON(`/tasks/${encodeURIComponent(taskId)}`);
    const bucket = state.buckets.get(sessionId);
    if (!bucket || bucket.taskId !== taskId) return;
    bucket.taskState = task;
    if (state.sessionId === sessionId) renderInspector();
  } catch {
    // 任务详情只是补充信息，取不到就保留已有内容
  }
}

async function cancelTask(taskId) {
  if (!taskId) return null;
  try {
    const payload = await requestJSON(`/tasks/${encodeURIComponent(taskId)}/cancel`, { method: 'POST' });
    return payload?.status || null;
  } catch {
    return null;
  }
}

async function loadTrace() {
  const taskId = activeTaskId();
  const sessionId = state.sessionId;
  if (!taskId) {
    showToast(tr('app.trace.needSearch'));
    return;
  }
  const button = els.traceButton;
  let unlockButton = null;
  if (button) {
    if (button.disabled) return;
    // 冻结当前宽度，避免加载态文案变化导致按钮尺寸跳动
    const frozenWidth = button.getBoundingClientRect().width;
    button.style.width = `${frozenWidth}px`;
    button.disabled = true;
    setTraceButtonLabel(tr('app.trace.loading'));
    unlockButton = (label) => {
      button.style.width = '';
      button.disabled = false;
      setTraceButtonLabel(label);
    };
  }
  try {
    const trace = await requestJSON(`/tasks/${encodeURIComponent(taskId)}/trace`);
    // 期间切换了会话就只缓存到原会话，不要画到当前面板上
    const bucket = state.buckets.get(sessionId);
    if (bucket) bucket.trace = trace;
    if (state.sessionId !== sessionId) return;
    renderTrace();
    setInspectorTab('trace');
  } catch (error) {
    if (state.sessionId !== sessionId) return;
    if (unlockButton) unlockButton(tr('app.trace.refresh'));
    showToast(tr('app.trace.loadFailed', { code: error.code || 'ERROR', message: error.message }));
  }
}

async function downloadArtifact(button) {
  const artifactId = button.dataset.artifactId;
  const filename = button.dataset.artifactName || 'sequence.fasta';
  const label = button.querySelector('.ripple-text');
  // 冻结宽度，避免“正在下载…”文案变化导致按钮尺寸跳动
  button.style.width = `${button.getBoundingClientRect().width}px`;
  button.disabled = true;
  if (label) label.textContent = tr('app.evidence.downloading');
  try {
    const response = await fetch(`/artifacts/${artifactId.split('/').map(encodeURIComponent).join('/')}`);
    if (!response.ok) {
      let detail = {};
      try { detail = (await response.json()).error || {}; } catch { detail = {}; }
      throw new ApiError(detail.code || `HTTP_${response.status}`, detail.message || tr('app.evidence.downloadFailedShort'), Boolean(detail.retryable), response.status);
    }
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
    showToast(tr('app.evidence.downloadStarted'));
  } catch (error) {
    showToast(tr('app.evidence.downloadFailed', { code: error.code || 'ERROR', message: error.message }));
  } finally {
    button.disabled = false;
    button.style.width = '';
    if (label) label.textContent = tr('app.evidence.download');
  }
}

function focusEvidenceTarget(targetId) {
  if (!targetId) return;
  const target = document.getElementById(targetId);
  if (!target) return;
  target.scrollIntoView({ behavior: 'smooth', block: 'center' });
  target.animate(
    [
      { boxShadow: '0 0 0 0 rgba(11,104,92,0)' },
      { boxShadow: '0 0 0 3px rgba(11,104,92,.22)' },
      { boxShadow: '0 0 0 0 rgba(11,104,92,0)' },
    ],
    { duration: 700, easing: 'ease-out' },
  );
}

function promptTextFor(button) {
  const key = button.dataset.promptKey;
  return key ? tr(key) : (button.dataset.prompt || '');
}

function setPaneCollapsed(side, collapsed) {
  els.appWindow.classList.toggle(`${side}-collapsed`, collapsed);
}

function bindEvents() {
  els.promptInput.addEventListener('input', () => {
    syncComposerScroll();
    syncSendButtonState();
  });
  els.promptInput.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      sendPrompt();
    }
  });
  els.sendButton.addEventListener('click', sendPrompt);
  els.newSessionButton.addEventListener('click', () => createSession());
  els.menuNewSession.addEventListener('click', () => { closeMenus(); createSession(); });
  els.menuCopySession.addEventListener('click', () => { closeMenus(); copyText(state.sessionId, tr('app.label.sessionId')); });
  els.menuToggleLeft.addEventListener('click', () => { closeMenus(); setPaneCollapsed('left', !els.appWindow.classList.contains('left-collapsed')); });
  els.menuToggleRight.addEventListener('click', () => { closeMenus(); setPaneCollapsed('right', !els.appWindow.classList.contains('right-collapsed')); });
  els.menuFocusInput.addEventListener('click', () => { closeMenus(); els.promptInput.focus(); });
  els.collapseLeft.addEventListener('click', () => setPaneCollapsed('left', true));
  els.restoreLeft.addEventListener('click', () => setPaneCollapsed('left', false));
  els.collapseRight.addEventListener('click', () => setPaneCollapsed('right', true));
  els.restoreRight.addEventListener('click', () => setPaneCollapsed('right', false));
  els.evidenceTab.addEventListener('click', () => setInspectorTab('evidence'));
  els.traceTab.addEventListener('click', () => {
    setInspectorTab('trace');
    if (activeTaskId() && !activeTrace()) loadTrace();
  });

  setupSettingsPage();
  document.addEventListener('localechange', relocalizeApp);

  els.messageList.addEventListener('click', (event) => {
    if (event.target.closest('#retryConnection')) {
      window.location.reload();
      return;
    }
    const promptButton = event.target.closest('[data-prompt], [data-prompt-key]');
    if (promptButton) {
      els.promptInput.value = promptTextFor(promptButton);
      syncComposerScroll();
      syncSendButtonState();
      els.promptInput.focus();
      return;
    }
    const citation = event.target.closest('[data-evidence-target]');
    if (citation) {
      focusEvidenceTarget(citation.dataset.evidenceTarget);
      return;
    }
    const download = event.target.closest('[data-artifact-id]');
    if (download) downloadArtifact(download);
  });

  // 消息刻度轨：悬停放大并预览，点击定位到对应消息
  els.messageRail.addEventListener('pointermove', (event) => {
    const rect = els.messageRail.getBoundingClientRect();
    const tickIndex = hitRailTick(event.clientX - rect.left, event.clientY - rect.top);
    if (tickIndex < 0) {
      if (railState.hoverIndex >= 0 || railState.hoverFrame) resetRailHover();
      return;
    }
    if (railState.suppressPreview && tickIndex !== railState.lastJumpIndex) {
      railState.suppressPreview = false;
    }
    if (tickIndex !== railState.hoverIndex) scheduleRailHover(tickIndex);
    if (!railState.suppressPreview) showRailPreview(tickIndex);
  });

  els.messageRail.addEventListener('pointerleave', () => {
    railState.suppressPreview = false;
    railState.lastJumpIndex = -1;
    resetRailHover();
  });

  els.messageRail.addEventListener('pointercancel', () => {
    railState.suppressPreview = false;
    resetRailHover();
  });

  els.messageRail.addEventListener('pointerdown', (event) => {
    if (event.button !== 0) return;
    const rect = els.messageRail.getBoundingClientRect();
    // 以坐标命中而不是 event.target 命中，避免 8×2px 可见线条造成点击死区
    const tickIndex = hitRailTick(event.clientX - rect.left, event.clientY - rect.top);
    if (tickIndex < 0) return;
    event.preventDefault();
    railJumpTo(tickIndex);
  });

  els.conversationScroll.addEventListener('wheel', () => {
    cancelRailScroll();
    // 滚轮滚动后再判断位置，避免从底部向上滚动的第一下被误判为仍在底部
    requestAnimationFrame(syncScrollBottomButton);
  }, { passive: true });
  els.conversationScroll.addEventListener('touchstart', cancelRailScroll, { passive: true });

  els.scrollBottomButton?.addEventListener('click', () => {
    const container = els.conversationScroll;
    if (!container) return;
    railScrollTo(container.scrollHeight);
  });

  els.conversationScroll.addEventListener('scroll', () => {
    if (railState.scrollFrame) return;
    railState.scrollFrame = requestAnimationFrame(() => {
      railState.scrollFrame = 0;
      // 程序化滚动期间保持锁定；用户明显滚离定位点后恢复按视口顶部计算
      if (railState.pinnedIndex >= 0 && !railState.scrollAnimationFrame) {
        const threshold = Math.max(80, els.conversationScroll.clientHeight * 0.3);
        if (Math.abs(els.conversationScroll.scrollTop - railState.pinnedScrollTop) > threshold) {
          railState.pinnedIndex = -1;
        }
      }
      const container = els.conversationScroll;
      if (container.scrollHeight - container.scrollTop - container.clientHeight <= 24) {
        hideScrollBottomButton();
      }
      updateCurrentRailTick();
      syncConversationFade();
    });
  }, { passive: true });

  document.querySelectorAll('.prompt-shortcut').forEach((button) => {
    button.addEventListener('click', () => {
      els.promptInput.value = promptTextFor(button);
      syncComposerScroll();
      syncSendButtonState();
      els.promptInput.focus();
    });
  });

  els.evidenceInspector.addEventListener('click', (event) => {
    const item = event.target.closest('[data-evidence-target]');
    if (!item) return;
    document.querySelectorAll('.evidence-item').forEach((candidate) => candidate.classList.toggle('active', candidate === item));
    focusEvidenceTarget(item.dataset.evidenceTarget);
  });

  els.traceButton.addEventListener('click', () => loadTrace());

  // 删除菜单浮动在 body 层，事件统一在 document 上代理
  document.addEventListener('click', (event) => {
    const retry = event.target.closest('[data-history-action="retry"]');
    if (retry) {
      loadSessions({ quiet: false });
      return;
    }
    const renameOpen = event.target.closest('[data-rename-session-id]');
    if (renameOpen) {
      event.preventDefault();
      event.stopPropagation();
      openSessionRename(renameOpen.dataset.renameSessionId);
      return;
    }
    const renameCancel = event.target.closest('[data-rename-cancel]');
    if (renameCancel) {
      event.preventDefault();
      event.stopPropagation();
      closeSessionRename(renameCancel.dataset.renameCancel);
      return;
    }
    const renameCommit = event.target.closest('[data-rename-commit]');
    if (renameCommit) {
      event.preventDefault();
      event.stopPropagation();
      commitSessionRename(renameCommit.dataset.renameCommit);
      return;
    }
    const copyTask = event.target.closest('[data-copy-task-id]');
    if (copyTask) {
      event.preventDefault();
      event.stopPropagation();
      if (copyTask.dataset.copyTaskId) {
        copyText(copyTask.dataset.copyTaskId, tr('app.label.taskId'));
        closeHistoryMenus();
      }
      return;
    }
    const deleteButton = event.target.closest('[data-delete-session-id]');
    if (deleteButton) {
      event.preventDefault();
      event.stopPropagation();
      openDeleteConfirm(deleteButton.dataset.deleteSessionId);
      return;
    }
    const menuSummary = event.target.closest('.history-more > summary');
    if (menuSummary) {
      if (state.historyLoading) {
        event.preventDefault();
        return;
      }
      const currentMenu = menuSummary.parentElement;
      document.querySelectorAll('.history-more[open]').forEach((menu) => {
        if (menu !== currentMenu) menu.removeAttribute('open');
      });
      return;
    }
    const row = event.target.closest('[data-session-id]');
    if (row && !row.disabled) openSession(row.dataset.sessionId);
  });

  els.historyList.addEventListener('input', (event) => {
    const input = event.target.closest('.session-rename-input');
    if (!input) return;
    autoGrowRenameInput(input);
    syncRenameActions(input.parentElement);
  });

  els.historyList.addEventListener('keydown', (event) => {
    const input = event.target.closest('.session-rename-input');
    if (!input) return;
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      commitSessionRename(input.dataset.renameInput);
    } else if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      closeSessionRename(input.dataset.renameInput);
    }
  });

  els.historyList.addEventListener('toggle', (event) => {
    const menu = event.target;
    if (!(menu instanceof HTMLElement) || !menu.classList.contains('history-more')) return;
    if (!menu.open) {
      if (state.historyMenu?.menu === menu) detachHistoryMenu();
      return;
    }
    attachHistoryMenu(menu);
  }, true);

  // 浮层用视口坐标定位，滚动或改变窗口尺寸时直接收起，避免和会话项错位
  document.addEventListener('scroll', () => {
    if (state.historyMenu) closeHistoryMenus();
  }, true);
  window.addEventListener('resize', () => {
    if (state.historyMenu) closeHistoryMenus();
  });


  els.cancelDeleteButton.addEventListener('click', () => closeDeleteConfirm());
  els.confirmDeleteButton.addEventListener('click', confirmDeleteSession);
  els.deleteConfirmModal.addEventListener('click', (event) => {
    if (event.target === els.deleteConfirmModal) closeDeleteConfirm();
  });


  document.addEventListener('click', (event) => {
    if (!event.target.closest('.menu-dropdown') || event.target.closest('.menu-item')) closeMenus();
    if (!event.target.closest('.history-more')) closeHistoryMenus();
  });

  document.addEventListener('keydown', (event) => {
    // 设置页是模态：期间挂起工作台快捷键（Esc 由设置页自己的捕获监听处理）
    if (isSettingsOpen()) return;
    if (!els.deleteConfirmModal.hidden) {
      if (event.key === 'Escape') {
        event.preventDefault();
        closeDeleteConfirm();
        return;
      }
      if (event.key === 'Tab') {
        const focusTargets = [els.cancelDeleteButton, els.confirmDeleteButton];
        const currentIndex = focusTargets.indexOf(document.activeElement);
        if (event.shiftKey && currentIndex <= 0) {
          event.preventDefault();
          focusTargets[focusTargets.length - 1].focus();
        } else if (!event.shiftKey && currentIndex === focusTargets.length - 1) {
          event.preventDefault();
          focusTargets[0].focus();
        }
      }
    return;
    }
    if (event.key === 'Escape') {
      closeMenus();
      closeHistoryMenus();
      railState.suppressPreview = false;
      resetRailHover();
      return;
    }
    const ctrl = event.ctrlKey || event.metaKey;
    if (ctrl && event.key.toLowerCase() === 'n') {
      event.preventDefault();
      createSession();
    } else if (ctrl && event.key.toLowerCase() === 'l') {
      event.preventDefault();
      els.promptInput.focus();
    } else if (ctrl && event.key.toLowerCase() === 'b') {
      event.preventDefault();
      if (event.shiftKey) setPaneCollapsed('right', !els.appWindow.classList.contains('right-collapsed'));
      else setPaneCollapsed('left', !els.appWindow.classList.contains('left-collapsed'));
    }
  });

  setupMenus();
  setupSplitters();
}

const REDUCE_TRANSPARENCY_KEY = 'bioinsight.reduce-transparency';

function setupGlassSurfaces() {
  // 表镜追光：事件委托 + rAF 合帧，只在精准指针设备上启用
  if (window.matchMedia('(hover: hover) and (pointer: fine)').matches) {
    let frame = 0;
    document.addEventListener('pointermove', (event) => {
      const target = event.target instanceof Element
        ? event.target.closest('.command-button, .send-button')
        : null;
      if (!target) return;
      const rect = target.getBoundingClientRect();
      const mx = `${event.clientX - rect.left}px`;
      const my = `${event.clientY - rect.top}px`;
      if (frame) cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        target.style.setProperty('--mx', mx);
        target.style.setProperty('--my', my);
      });
    }, { passive: true });
  }

  // 降低透明度：显式选择优先，未选择时跟随系统
  const media = window.matchMedia('(prefers-reduced-transparency: reduce)');
  let stored = null;
  try {
    stored = window.localStorage.getItem(REDUCE_TRANSPARENCY_KEY);
  } catch (error) {
    stored = null;
  }
  const apply = () => {
    const enabled = stored === null ? media.matches : stored === 'true';
    document.documentElement.dataset.reduceTransparency = enabled ? 'true' : 'false';
    if (!els.menuToggleTransparency) return;
    els.menuToggleTransparency.setAttribute('aria-checked', String(enabled));
    if (els.transparencyState) {
      els.transparencyState.textContent = stored === null
        ? tr('app.transparency.system')
        : enabled ? tr('app.transparency.on') : tr('app.transparency.off');
    }
  };
  if (els.menuToggleTransparency) {
    els.menuToggleTransparency.addEventListener('click', () => {
      const enabled = stored === null ? media.matches : stored === 'true';
      stored = enabled ? 'false' : 'true';
      try {
        window.localStorage.setItem(REDUCE_TRANSPARENCY_KEY, stored);
      } catch (error) {
        // 隐私模式无法持久化时，仅本次生效
      }
      apply();
    });
  }
  media.addEventListener('change', apply);
  document.addEventListener('localechange', apply);
  apply();
}

function setupSplitters() {
  let dragState = null;

  document.querySelectorAll('.splitter').forEach((splitter) => {
    splitter.addEventListener('pointerdown', (event) => {
      const side = splitter.dataset.resize;
      const pane = document.querySelector(side === 'left' ? '.left-pane' : '.right-pane');
      dragState = { side, startX: event.clientX, startWidth: pane.getBoundingClientRect().width };
      splitter.setPointerCapture(event.pointerId);
      document.body.style.cursor = 'col-resize';
      event.preventDefault();
    });
    splitter.addEventListener('keydown', (event) => {
      if (!['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
      const side = splitter.dataset.resize;
      const current = side === 'left'
        ? document.querySelector('.left-pane').getBoundingClientRect().width
        : document.querySelector('.right-pane').getBoundingClientRect().width;
      const delta = event.key === 'ArrowRight' ? 12 : -12;
      resizePane(side, current + (side === 'left' ? delta : -delta));
      event.preventDefault();
    });
  });

  window.addEventListener('pointermove', (event) => {
    if (!dragState) return;
    const delta = event.clientX - dragState.startX;
    const width = dragState.side === 'left'
      ? dragState.startWidth + delta
      : dragState.startWidth - delta;
    resizePane(dragState.side, width);
  });
  window.addEventListener('pointerup', () => {
    dragState = null;
    document.body.style.cursor = '';
  });
  window.addEventListener('blur', () => {
    dragState = null;
    document.body.style.cursor = '';
  });
}

function resizePane(side, width) {
  if (side === 'left') {
    els.workspace.style.setProperty('--left-width', `${Math.max(190, Math.min(330, width))}px`);
  } else {
    els.workspace.style.setProperty('--right-width', `${Math.max(260, Math.min(430, width))}px`);
  }
}

/* ---------- 设置页 ---------- */

const settingsState = { view: null, loaded: false, dirty: false, localeOpen: false, pendingLocale: null };

const LOCALE_OPTIONS = [
  { value: 'zh-CN', label: '简体中文' },
  { value: 'en-US', label: 'English' },
];

function tr(key, vars) {
  return window.i18n ? window.i18n.t(key, vars) : key;
}

function settingsNode(id) {
  return document.getElementById(id);
}

function isSettingsOpen() {
  const page = settingsNode('settingsPage');
  return Boolean(page && !page.hidden);
}

function setupSettingsPage() {
  const trigger = settingsNode('settingsButton');
  const page = settingsNode('settingsPage');
  const scrim = settingsNode('settingsScrim');
  if (!trigger || !page) return;

  // 设置面板与遮罩都按窗口定位，挂到 app-window 下才能用 absolute 参照窗口
  const windowShell = document.querySelector('.app-window');
  if (windowShell) {
    if (scrim && scrim.parentElement !== windowShell) windowShell.appendChild(scrim);
    if (page.parentElement !== windowShell) windowShell.appendChild(page);
  }

  trigger.addEventListener('click', openSettingsPage);
  settingsNode('settingsClose')?.addEventListener('click', closeSettingsPage);
  scrim?.addEventListener('click', closeSettingsPage);

  page.querySelectorAll('.settings-nav-item').forEach((item) => {
    item.addEventListener('click', () => activateSettingsTab(item.dataset.tab));
  });

  ['settingsBaseUrl', 'settingsModel', 'settingsApiKey', 'settingsNcbiEmail', 'settingsNcbiKey'].forEach((id) => {
    settingsNode(id)?.addEventListener('input', () => {
      settingsState.dirty = true;
      hideSettingsSkip();
    });
  });

  setupLocaleSelect();

  settingsNode('settingsSave')?.addEventListener('click', () => saveSettings({ verify: true }));
  settingsNode('settingsSkipVerify')?.addEventListener('click', () => saveSettings({ verify: false }));

  document.addEventListener('localechange', () => {
    renderSettingsKeyHint();
    syncLocaleSelect();
  });

  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape' || page.hidden) return;
    // 下拉展开时先交给下拉自己收起，避免一次 Esc 连设置页一起关掉
    if (settingsState.localeOpen) return;
    event.stopPropagation();
    closeSettingsPage();
  }, true);
}

function openSettingsPage() {
  const page = settingsNode('settingsPage');
  const scrim = settingsNode('settingsScrim');
  if (!page) return;
  closeMenus();
  setMenuGroupsInert(true);
  if (scrim) scrim.hidden = false;
  page.hidden = false;
  document.querySelector('.app-window')?.classList.add('settings-open');
  requestAnimationFrame(() => {
    scrim?.classList.add('is-open');
    page.classList.add('is-open');
  });
  activateSettingsTab('model');
  loadSettings();
  page.focus({ preventScroll: true });
}

// 设置页按模态处理：这期间标题栏菜单整体不可交互
function setMenuGroupsInert(disabled) {
  const groups = document.querySelector('.menu-groups');
  if (!groups) return;
  groups.inert = disabled;
}

function closeSettingsPage() {
  const page = settingsNode('settingsPage');
  const scrim = settingsNode('settingsScrim');
  if (!page || page.hidden) return;
  setLocaleSelectOpen(false);
  // 未保存就离开：语种选择回到当前实际语种
  settingsState.pendingLocale = null;
  syncLocaleSelect();
  page.classList.remove('is-open');
  scrim?.classList.remove('is-open');
  window.setTimeout(() => {
    page.hidden = true;
    if (scrim) scrim.hidden = true;
    document.querySelector('.app-window')?.classList.remove('settings-open');
    setMenuGroupsInert(false);
  }, 180);
  settingsState.dirty = false;
  hideSettingsSkip();
}

function activateSettingsTab(name) {
  document.querySelectorAll('.settings-nav-item').forEach((item) => {
    const active = item.dataset.tab === name;
    item.classList.toggle('is-active', active);
    if (active) {
      item.setAttribute('aria-current', 'page');
    } else {
      item.removeAttribute('aria-current');
    }
  });
  document.querySelectorAll('.settings-panel').forEach((panel) => {
    const active = panel.dataset.panel === name;
    panel.classList.toggle('is-active', active);
    panel.hidden = !active;
  });
}

async function loadSettings() {
  settingsState.pendingLocale = null;
  if (settingsState.loaded) {
    renderSettingsKeyHint();
    return;
  }
  setSettingsStatus(tr('settings.status.loading'));
  try {
    const view = await requestJSON('/settings');
    settingsState.view = view;
    settingsState.loaded = true;
    settingsNode('settingsBaseUrl').value = view.llm.base_url || '';
    settingsNode('settingsModel').value = view.llm.model || '';
    settingsNode('settingsNcbiEmail').value = view.ncbi.email || '';
    settingsNode('settingsApiKey').value = '';
    settingsNode('settingsNcbiKey').value = '';
    syncLocaleSelect();
    renderSettingsKeyHint();
    setSettingsStatus(tr('settings.status.ready'));
  } catch (error) {
    setSettingsStatus(error.message || tr('settings.toast.loadFailed'), { error: true });
  }
}

function renderSettingsKeyHint() {
  const hint = settingsNode('settingsKeyHint');
  const view = settingsState.view;
  if (!hint || !view) return;
  hint.textContent = view.llm.api_key_masked
    ? tr('settings.note.key', { masked: view.llm.api_key_masked })
    : tr('settings.note.noKey');
}

function syncLocaleSelect() {
  const triggerLabel = settingsNode('settingsLocaleLabel');
  const panel = settingsNode('settingsLocalePanel');
  const active = window.i18n ? window.i18n.getLocale() : 'zh-CN';
  const locale = settingsState.pendingLocale || active;
  const current = LOCALE_OPTIONS.find((item) => item.value === locale) || LOCALE_OPTIONS[0];
  if (triggerLabel) triggerLabel.textContent = current.label;
  panel?.querySelectorAll('.settings-select-option').forEach((option) => {
    const selected = option.dataset.locale === current.value;
    option.classList.toggle('is-selected', selected);
    option.setAttribute('aria-selected', String(selected));
  });
}

// 语种只在保存成功后才真正切换，关闭面板或未保存时丢弃草稿
function applyPendingLocale() {
  const next = settingsState.pendingLocale;
  if (!next) return;
  settingsState.pendingLocale = null;
  window.i18n?.setLocale(next);
  syncLocaleSelect();
}

function setLocaleSelectOpen(open, { focusTrigger = false } = {}) {
  const root = settingsNode('settingsLocale');
  const trigger = settingsNode('settingsLocaleTrigger');
  const panel = settingsNode('settingsLocalePanel');
  if (!root || !trigger || !panel || settingsState.localeOpen === open) return;
  settingsState.localeOpen = open;
  panel.hidden = !open;
  root.classList.toggle('is-open', open);
  trigger.setAttribute('aria-expanded', String(open));
  if (!open && focusTrigger) trigger.focus();
}

function setupLocaleSelect() {
  const root = settingsNode('settingsLocale');
  const trigger = settingsNode('settingsLocaleTrigger');
  const panel = settingsNode('settingsLocalePanel');
  if (!root || !trigger || !panel) return;

  const options = () => [...panel.querySelectorAll('.settings-select-option')];

  const choose = (option) => {
    // 只记为待保存值，界面语种在点击「保存」后才切换
    settingsState.pendingLocale = option.dataset.locale;
    settingsState.dirty = true;
    syncLocaleSelect();
    setLocaleSelectOpen(false, { focusTrigger: true });
  };

  trigger.addEventListener('click', () => {
    setLocaleSelectOpen(!settingsState.localeOpen);
    if (settingsState.localeOpen) {
      const current = options().find((item) => item.getAttribute('aria-selected') === 'true') || options()[0];
      current?.focus();
    }
  });

  trigger.addEventListener('keydown', (event) => {
    if (['ArrowDown', 'Enter', ' '].includes(event.key)) {
      event.preventDefault();
      setLocaleSelectOpen(true);
      const current = options().find((item) => item.getAttribute('aria-selected') === 'true') || options()[0];
      current?.focus();
    } else if (event.key === 'Escape') {
      setLocaleSelectOpen(false, { focusTrigger: true });
    }
  });

  options().forEach((option) => {
    option.addEventListener('click', () => choose(option));
    option.addEventListener('keydown', (event) => {
      const list = options();
      const index = list.indexOf(option);
      if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
        event.preventDefault();
        const next = event.key === 'ArrowDown'
          ? (index + 1) % list.length
          : (index - 1 + list.length) % list.length;
        list[next].focus();
      } else if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        choose(option);
      } else if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        setLocaleSelectOpen(false, { focusTrigger: true });
      } else if (event.key === 'Tab') {
        setLocaleSelectOpen(false);
      }
    });
  });

  document.addEventListener('click', (event) => {
    if (settingsState.localeOpen && !root.contains(event.target)) setLocaleSelectOpen(false);
  });

  syncLocaleSelect();
}

async function saveSettings({ verify }) {
  const button = settingsNode('settingsSave');
  const payload = {
    llm: {
      base_url: settingsNode('settingsBaseUrl').value.trim(),
      model: settingsNode('settingsModel').value.trim(),
      api_key: settingsNode('settingsApiKey').value.trim() || null,
    },
    ncbi: {
      email: settingsNode('settingsNcbiEmail').value.trim(),
      api_key: settingsNode('settingsNcbiKey').value.trim() || null,
    },
    verify,
  };
  if (button) button.disabled = true;
  setSettingsStatus(tr('settings.status.saving'));
  try {
    const view = await requestJSON('/settings', { method: 'PUT', body: JSON.stringify(payload) });
    settingsState.view = view;
    settingsNode('settingsApiKey').value = '';
    settingsNode('settingsNcbiKey').value = '';
    applyPendingLocale();
    renderSettingsKeyHint();
    setSettingsStatus(tr('settings.status.saved'));
    showToast(tr('settings.toast.saved'));
    settingsState.dirty = false;
    hideSettingsSkip();
    rememberOnboardingDismissed();
  } catch (error) {
    setSettingsStatus(error.message || tr('settings.status.failed'), { error: true });
    if (verify) {
      const skip = settingsNode('settingsSkipVerify');
      if (skip) skip.hidden = false;
    }
  } finally {
    if (button) button.disabled = false;
  }
}

function setSettingsStatus(message, { error = false } = {}) {
  const status = settingsNode('settingsStatus');
  if (!status) return;
  status.textContent = message;
  status.classList.toggle('is-error', error);
}

function hideSettingsSkip() {
  const skip = settingsNode('settingsSkipVerify');
  if (skip) skip.hidden = true;
}

// 首启引导：模型未配置时铺满整个工作台，填完或跳过后才回到正常界面
const ONBOARDING_DISMISSED_KEY = 'bioinsight.onboarding.dismissed';
const onboardingState = { open: false, verify: true, submitting: false };

function onboardingNode(id) {
  return document.getElementById(id);
}

function onboardingDismissed() {
  try {
    return window.localStorage?.getItem(ONBOARDING_DISMISSED_KEY) === '1';
  } catch {
    return false;
  }
}

function rememberOnboardingDismissed() {
  try {
    window.localStorage?.setItem(ONBOARDING_DISMISSED_KEY, '1');
  } catch {
    // 隐私模式下写不进去也不影响本次使用
  }
}

function setOnboardingStatus(message, { error = false } = {}) {
  const status = onboardingNode('onboardingStatus');
  if (!status) return;
  status.textContent = message || '';
  status.classList.toggle('is-error', error);
}

function showOnboarding(view) {
  const overlay = onboardingNode('onboarding');
  if (!overlay || onboardingState.open) return;
  const llm = view?.llm || {};
  const ncbi = view?.ncbi || {};
  onboardingState.open = true;
  onboardingState.verify = true;
  onboardingState.submitting = false;
  onboardingNode('onboardingBaseUrl').value = llm.base_url || '';
  onboardingNode('onboardingModel').value = llm.model || '';
  onboardingNode('onboardingApiKey').value = '';
  onboardingNode('onboardingNcbiEmail').value = ncbi.email || '';
  onboardingNode('onboardingNcbiKey').value = '';
  const submit = onboardingNode('onboardingSubmit');
  if (submit) {
    submit.textContent = tr('onboarding.submit');
    submit.disabled = false;
  }
  setOnboardingStatus('');
  overlay.hidden = false;
  document.getElementById('appWindow')?.setAttribute('inert', '');
  requestAnimationFrame(() => {
    overlay.classList.add('is-open');
    onboardingNode('onboardingBaseUrl')?.focus({ preventScroll: true });
  });
}

function hideOnboarding() {
  const overlay = onboardingNode('onboarding');
  if (!overlay || !onboardingState.open) return;
  onboardingState.open = false;
  overlay.classList.remove('is-open');
  document.getElementById('appWindow')?.removeAttribute('inert');
  window.setTimeout(() => {
    if (!onboardingState.open) overlay.hidden = true;
  }, 180);
}

async function maybeShowOnboarding() {
  if (onboardingDismissed()) return;
  let view;
  try {
    view = await requestJSON('/settings');
  } catch {
    return;
  }
  const llm = view?.llm || {};
  if (llm.has_api_key && llm.base_url && llm.model) {
    rememberOnboardingDismissed();
    return;
  }
  showOnboarding(view);
}

function skipOnboarding() {
  rememberOnboardingDismissed();
  hideOnboarding();
  showToast(tr('onboarding.toast.skipped'));
}

async function submitOnboarding() {
  if (onboardingState.submitting) return;
  const baseUrl = onboardingNode('onboardingBaseUrl').value.trim();
  const model = onboardingNode('onboardingModel').value.trim();
  const apiKey = onboardingNode('onboardingApiKey').value.trim();
  const email = onboardingNode('onboardingNcbiEmail').value.trim();
  const ncbiKey = onboardingNode('onboardingNcbiKey').value.trim();
  if (!baseUrl || !model || !apiKey || !email) {
    setOnboardingStatus(tr('onboarding.status.missing'), { error: true });
    return;
  }
  const submit = onboardingNode('onboardingSubmit');
  onboardingState.submitting = true;
  if (submit) submit.disabled = true;
  setOnboardingStatus(tr('onboarding.status.validating'));
  try {
    await requestJSON('/settings', {
      method: 'PUT',
      body: JSON.stringify({
        llm: { base_url: baseUrl, model, api_key: apiKey },
        ncbi: { email, api_key: ncbiKey || null },
        verify: onboardingState.verify,
      }),
    });
    rememberOnboardingDismissed();
    setOnboardingStatus(tr('onboarding.status.saved'));
    showToast(tr('onboarding.toast.saved'));
    window.setTimeout(hideOnboarding, 320);
  } catch (error) {
    // 连通性校验失败时允许用户自行承担风险继续保存
    if (onboardingState.verify) {
      onboardingState.verify = false;
      if (submit) submit.textContent = tr('onboarding.submitAnyway');
    }
    setOnboardingStatus(error.message || tr('settings.status.failed'), { error: true });
  } finally {
    onboardingState.submitting = false;
    if (submit) submit.disabled = false;
  }
}

function setupOnboarding() {
  onboardingNode('onboardingSkip')?.addEventListener('click', skipOnboarding);
  onboardingNode('onboardingSubmit')?.addEventListener('click', submitOnboarding);
  document.querySelectorAll('.onboarding input').forEach((input) => {
    input.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') submitOnboarding();
    });
  });
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', init);
} else {
  init();
}

function exportEvidence(format) {
  const taskId = activeTaskId();
  if (!taskId) {
    showToast(tr('app.trace.needSearch'));
    return;
  }
  const extension = format === 'bibtex' ? 'bib' : 'md';
  const link = document.createElement('a');
  link.href = `${API_BASE}/tasks/${encodeURIComponent(taskId)}/export?format=${format}`;
  link.download = `bioinsight-${taskId}.${extension}`;
  document.body.appendChild(link);
  link.click();
  link.remove();
}

document.addEventListener('click', (event) => {
  const trigger = event.target.closest('[data-export-format]');
  if (!trigger) {
    return;
  }
  exportEvidence(trigger.dataset.exportFormat);
});
