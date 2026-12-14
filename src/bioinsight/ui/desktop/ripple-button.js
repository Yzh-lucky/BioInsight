/**
 * RippleButton —— Inspira UI / Magic UI RippleButton 的 vanilla JS 等价实现
 *
 * 组件 API（与规范一致）：
 *   rippleColor = "#add8e6"  涟漪颜色
 *   duration    = 600        动画时长（毫秒）
 *
 * 行为：
 *   - click 时以鼠标点击点为圆心生成正圆，直径 = max(rect.width, rect.height)
 *   - 每次点击独立创建圆，允许叠加，动画结束后移除
 *   - 涟漪层 absolute inset-0、pointer-events: none，文字用 z-index 置于其上
 *
 * 用法：
 *   RippleButton.init('.command-button, .send-button, .prompt-shortcut')
 *   RippleButton.attach(element, { rippleColor, duration })
 */
(function () {
  'use strict';

  const DEFAULTS = { rippleColor: '#add8e6', duration: 600 };

  // 把按钮里的裸文本包进 span，保证文字绘制在涟漪之上
  function wrapTextNodes(button) {
    Array.from(button.childNodes).forEach((node) => {
      if (node.nodeType === 3 && node.textContent.trim() !== '') {
        const span = document.createElement('span');
        span.className = 'ripple-text';
        node.parentNode.insertBefore(span, node);
        span.appendChild(node);
      }
    });
  }

  function prepare(button) {
    if (button.querySelector(':scope > .ripple-layer')) return;
    button.classList.add('has-ripple');
    wrapTextNodes(button);
    const layer = document.createElement('span');
    layer.className = 'ripple-layer';
    button.insertBefore(layer, button.firstChild);
  }

  function spawn(button, event, options) {
    const layer = button.querySelector(':scope > .ripple-layer');
    if (!layer) return;
    const rect = button.getBoundingClientRect();
    const size = Math.max(rect.width, rect.height);
    const circle = document.createElement('span');
    circle.className = 'ripple';
    circle.style.width = `${size}px`;
    circle.style.height = `${size}px`;
    circle.style.left = `${event.clientX - rect.left - size / 2}px`;
    circle.style.top = `${event.clientY - rect.top - size / 2}px`;
    circle.style.setProperty('--ripple-color', options.rippleColor);
    circle.style.setProperty('--duration', `${options.duration}ms`);
    circle.style.animationDuration = `${options.duration}ms`;
    circle.addEventListener('animationend', () => circle.remove(), { once: true });
    // 动画被中断时的兜底清理，避免残留节点
    window.setTimeout(() => circle.remove(), options.duration + 120);
    layer.appendChild(circle);
  }

  function attach(button, options) {
    if (!button) return null;
    const opts = Object.assign({}, DEFAULTS, options);
    prepare(button);
    button.addEventListener('click', (event) => {
      spawn(button, event, opts);
    });
    return button;
  }

  function init(selector, options) {
    const opts = Object.assign({}, DEFAULTS, options);
    // 记录哪些按钮已在 pointerdown 阶段播过涟漪，避免同一次按压重复播放
    const pressedAt = new WeakMap();

    document.addEventListener('click', (event) => {
      const button = event.target.closest(selector);
      if (!button) return;
      const pressed = pressedAt.get(button);
      if (pressed && Date.now() - pressed < 800) {
        pressedAt.delete(button);
        return;
      }
      prepare(button);
      spawn(button, event, opts);
    });

    // 禁用按钮不会派发 click，甚至可能不参与命中测试：
    // 在 pointerdown 阶段按坐标找回被禁用的按钮，补上涟漪反馈
    document.addEventListener('pointerdown', (event) => {
      if (event.button !== 0) return;
      const direct = event.target.closest(selector);
      if (direct && !direct.disabled) return;
      let button = direct;
      if (!button) {
        button = Array.from(document.querySelectorAll(selector)).find((item) => {
          if (!item.disabled) return false;
          const rect = item.getBoundingClientRect();
          if (!rect.width || !rect.height) return false;
          return event.clientX >= rect.left && event.clientX <= rect.right
            && event.clientY >= rect.top && event.clientY <= rect.bottom;
        });
      }
      if (!button || !button.disabled) return;
      pressedAt.set(button, Date.now());
      prepare(button);
      spawn(button, event, opts);
    }, true);
  }

  window.RippleButton = { DEFAULTS, attach, init };
})();
