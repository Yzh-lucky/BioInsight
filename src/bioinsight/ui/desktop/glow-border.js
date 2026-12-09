/**
 * GlowBorder —— Inspira UI GlowBorder 的 vanilla JS 等价实现
 *
 * 组件 API（与规范一致，不可更改）：
 *   borderRadius = 10    圆角，写入 --border-radius
 *   borderWidth  = 2     描边宽度，写入 --border-width
 *   duration     = 10    动画时长（秒），写入 --glow-duration
 *   color1       = "#A07CFE"  紫
 *   color2       = "#FE8FB5"  粉
 *   color3       = "#FFBE7B"  橙
 *
 * 用法：GlowBorder.mount(container, { borderRadius: 16 })
 * 组件会在容器内创建 / 复用 .glow-border 覆盖层，仅通过 CSS 变量驱动，
 * 动画完全由 CSS 的 background-position 关键帧完成，不使用 JS 逐帧计算。
 */
(function () {
  'use strict';

  const DEFAULTS = {
    borderRadius: 10,
    borderWidth: 2,
    duration: 10,
    color1: '#A07CFE',
    color2: '#FE8FB5',
    color3: '#FFBE7B',
  };

  function mount(container, options) {
    if (!container) return null;
    const opts = Object.assign({}, DEFAULTS, options);

    let layer = container.querySelector(':scope > .glow-border');
    if (!layer) {
      layer = document.createElement('div');
      layer.className = 'glow-border';
      layer.setAttribute('aria-hidden', 'true');
      container.appendChild(layer);
    }

    layer.style.setProperty('--border-radius', `${opts.borderRadius}px`);
    layer.style.setProperty('--border-width', `${opts.borderWidth}px`);
    layer.style.setProperty('--glow-duration', `${opts.duration}s`);
    layer.style.setProperty('--glow-color-1', opts.color1);
    layer.style.setProperty('--glow-color-2', opts.color2);
    layer.style.setProperty('--glow-color-3', opts.color3);
    return layer;
  }

  window.GlowBorder = { DEFAULTS, mount };
})();
