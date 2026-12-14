const appWindow = document.querySelector('.app-window');
const workspace = document.querySelector('.workspace');
const leftCollapse = document.querySelector('.collapse-left');
const leftRestore = document.querySelector('.restore-left');
const rightCollapse = document.querySelector('.collapse-right');
const rightRestore = document.querySelector('.restore-right');
const tabs = Array.from(document.querySelectorAll('.inspector-tab'));
const evidenceItems = Array.from(document.querySelectorAll('.evidence-item'));
const citationTokens = Array.from(document.querySelectorAll('.citation-token'));
const textarea = document.querySelector('.composer textarea');
const sendButton = document.querySelector('.send-button');
const splitters = Array.from(document.querySelectorAll('.splitter'));

function setPaneCollapsed(side, collapsed) {
  appWindow.classList.toggle(`${side}-collapsed`, collapsed);
}

leftCollapse?.addEventListener('click', () => setPaneCollapsed('left', true));
leftRestore?.addEventListener('click', () => setPaneCollapsed('left', false));
rightCollapse?.addEventListener('click', () => setPaneCollapsed('right', true));
rightRestore?.addEventListener('click', () => setPaneCollapsed('right', false));

tabs.forEach((tab) => {
  tab.addEventListener('click', () => {
    const target = tab.dataset.tab;
    tabs.forEach((item) => {
      const active = item === tab;
      item.classList.toggle('active', active);
      item.setAttribute('aria-selected', String(active));
    });
    document.querySelectorAll('.inspector-panel').forEach((panel) => {
      panel.hidden = !panel.id.endsWith(target);
    });
  });
});

function selectEvidence(key) {
  evidenceItems.forEach((item) => {
    item.classList.toggle('active', item.dataset.evidenceKey === key);
  });
  citationTokens.forEach((token) => {
    token.classList.toggle('active', token.dataset.evidenceRef === key);
  });
}

evidenceItems.forEach((item) => {
  item.addEventListener('click', () => selectEvidence(item.dataset.evidenceKey));
});

citationTokens.forEach((token) => {
  token.addEventListener('mouseenter', () => selectEvidence(token.dataset.evidenceRef));
  token.addEventListener('focus', () => selectEvidence(token.dataset.evidenceRef));
  token.setAttribute('tabindex', '0');
});

textarea?.addEventListener('input', () => {
  textarea.style.height = '32px';
  textarea.style.height = `${Math.min(textarea.scrollHeight, 78)}px`;
});

function showPrototypeNotice(message = '设计样稿：该操作仅展示桌面交互状态，未连接后端。') {
  document.querySelector('.prototype-toast')?.remove();
  const toast = document.createElement('div');
  toast.className = 'prototype-toast';
  toast.setAttribute('role', 'status');
  toast.textContent = message;
  Object.assign(toast.style, {
    position: 'fixed',
    left: '50%',
    bottom: '48px',
    zIndex: '1000',
    transform: 'translateX(-50%) translateY(6px)',
    padding: '8px 11px',
    border: '1px solid #bccdc6',
    borderRadius: '7px',
    background: '#20312a',
    color: '#fff',
    fontSize: '10px',
    boxShadow: '0 10px 24px rgba(20,35,30,.18)',
    opacity: '0',
    transition: 'opacity 160ms ease, transform 160ms ease',
  });
  document.body.appendChild(toast);
  requestAnimationFrame(() => {
    toast.style.opacity = '1';
    toast.style.transform = 'translateX(-50%) translateY(0)';
  });
  setTimeout(() => {
    toast.style.opacity = '0';
    toast.style.transform = 'translateX(-50%) translateY(6px)';
    setTimeout(() => toast.remove(), 180);
  }, 2200);
}

document.querySelectorAll('.prototype-command, .more-records, .text-action, .download-button').forEach((button) => {
  button.addEventListener('click', (event) => {
    event.preventDefault();
    showPrototypeNotice();
  });
});

sendButton?.addEventListener('click', () => {
  if (!textarea?.value.trim()) {
    textarea?.focus();
    showPrototypeNotice('输入框已聚焦。设计样稿未连接真实检索服务。');
    return;
  }
  showPrototypeNotice('设计样稿：问题已保留在输入区，未发送到真实 Agent。');
});

let dragState = null;

splitters.forEach((splitter) => {
  splitter.addEventListener('pointerdown', (event) => {
    const side = splitter.dataset.resize;
    const currentWidth = side === 'left'
      ? document.querySelector('.left-pane').getBoundingClientRect().width
      : document.querySelector('.right-pane').getBoundingClientRect().width;
    dragState = { side, startX: event.clientX, startWidth: currentWidth, splitter };
    splitter.setPointerCapture(event.pointerId);
    document.body.style.cursor = 'col-resize';
    event.preventDefault();
  });

  splitter.addEventListener('keydown', (event) => {
    if (!['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
    const side = splitter.dataset.resize;
    const delta = event.key === 'ArrowLeft' ? -12 : 12;
    resizePane(side, (side === 'left' ? 244 : 322) + (side === 'left' ? delta : -delta));
    event.preventDefault();
  });
});

function resizePane(side, width) {
  if (side === 'left') {
    const clamped = Math.max(190, Math.min(330, width));
    workspace.style.setProperty('--left-width', `${clamped}px`);
  } else {
    const clamped = Math.max(260, Math.min(430, width));
    workspace.style.setProperty('--right-width', `${clamped}px`);
  }
}

window.addEventListener('pointermove', (event) => {
  if (!dragState) return;
  const delta = event.clientX - dragState.startX;
  const width = dragState.side === 'left'
    ? dragState.startWidth + delta
    : dragState.startWidth - delta;
  resizePane(dragState.side, width);
});

window.addEventListener('pointerup', () => {
  if (!dragState) return;
  dragState = null;
  document.body.style.cursor = '';
});

window.addEventListener('blur', () => {
  dragState = null;
  document.body.style.cursor = '';
});