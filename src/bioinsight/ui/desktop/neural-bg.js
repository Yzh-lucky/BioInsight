/**
 * NeuralBg —— 动态神经背景（vanilla JS，等价于 Vue 版 <NeuralBg /> 组件）
 *
 * 对应 Vue 组件的 props（均带默认值）：
 *   hue        色相，0–360，默认 188
 *   saturation 饱和度，0–1，默认 0.45
 *   chroma     色度（发光强度），0–1，默认 0.40
 *
 * 用法：NeuralBg.init(canvas, { hue, saturation, chroma })
 * 也可以在 init 之前修改 window.NEURAL_BG_CONFIG 做全局配置。
 */
(function () {
  'use strict';

  const DEFAULTS = { hue: 188, saturation: 0.45, chroma: 0.4 };
  window.NEURAL_BG_CONFIG = Object.assign({}, DEFAULTS);

  const LINK_DISTANCE = 168;      // 连线距离阈值 px
  const DRIFT_MIN = 2.5;          // 漂移速度下限 px/s
  const DRIFT_MAX = 7;            // 漂移速度上限 px/s
  const CLUSTER_AREA = 95000;     // 每多少平方像素一个聚簇
  const NODES_PER_CLUSTER = 7;    // 每个聚簇的节点数
  const MAX_NODES = 120;

  function init(canvas, options) {
    const config = Object.assign({}, window.NEURAL_BG_CONFIG, options);
    const hue = Number(config.hue) || 0;
    const sat = Math.min(1, Math.max(0, Number(config.saturation) || 0));
    const chroma = Math.min(1, Math.max(0, Number(config.chroma) || 0));

    const ctx = canvas.getContext('2d');
    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    let width = 0;
    let height = 0;
    let nodes = [];
    let rafId = 0;
    let lastTime = 0;
    let destroyed = false;

    function random(min, max) {
      return min + Math.random() * (max - min);
    }

    // 抖动网格布点：保证聚簇铺满整个容器，避免光效随机挤在一角
    function seed() {
      nodes = [];
      const targetClusters = Math.max(3, Math.round((width * height) / CLUSTER_AREA));
      const aspect = width / Math.max(1, height);
      const cols = Math.max(2, Math.round(Math.sqrt(targetClusters * aspect)));
      const rows = Math.max(2, Math.round(targetClusters / cols));
      for (let row = 0; row < rows && nodes.length < MAX_NODES; row++) {
        for (let col = 0; col < cols && nodes.length < MAX_NODES; col++) {
          const cx = ((col + random(0.18, 0.82)) / cols) * width;
          const cy = ((row + random(0.18, 0.82)) / rows) * height;
          const spread = random(80, 170);
          const count = Math.round(random(NODES_PER_CLUSTER * 0.6, NODES_PER_CLUSTER * 1.5));
          for (let i = 0; i < count && nodes.length < MAX_NODES; i++) {
            const angle = random(0, Math.PI * 2);
            // 三角形分布，让节点更靠近聚簇中心
            const dist = Math.abs(random(0, spread) + random(0, spread) - spread);
            const speed = random(DRIFT_MIN, DRIFT_MAX);
            const heading = random(0, Math.PI * 2);
            nodes.push({
              x: cx + Math.cos(angle) * dist,
              y: cy + Math.sin(angle) * dist,
              vx: Math.cos(heading) * speed,
              vy: Math.sin(heading) * speed,
              radius: random(0.9, 1.9),
              pulse: random(0, Math.PI * 2),
              pulseSpeed: random(0.35, 1.0),
            });
          }
        }
      }
    }

    function resize() {
      if (destroyed) return;
      const rect = canvas.getBoundingClientRect();
      if (rect.width < 2 || rect.height < 2) {
        // 布局尚未完成时稍后重试
        requestAnimationFrame(resize);
        return;
      }
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      width = Math.max(1, Math.round(rect.width));
      height = Math.max(1, Math.round(rect.height));
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      seed();
      canvas.dataset.neuralReady = '1';
      if (reducedMotion) draw(0);
    }

    function lineColor(alpha) {
      return `hsla(${hue}, ${sat * 100}%, 62%, ${alpha})`;
    }

    function haloColor(lightness, alpha) {
      return `hsla(${hue}, ${sat * 100}%, ${lightness}%, ${alpha})`;
    }

    function coreColor(alpha) {
      return `hsla(${hue}, ${Math.min(1, sat * 0.62) * 100}%, 92%, ${alpha})`;
    }

    function draw(time) {
      ctx.globalCompositeOperation = 'source-over';
      ctx.clearRect(0, 0, width, height);

      const seconds = time / 1000;

      // 1. 连线：距离越近越亮，轻微脉冲
      ctx.lineWidth = 1;
      const links = [];
      for (let i = 0; i < nodes.length; i++) {
        const a = nodes[i];
        for (let j = i + 1; j < nodes.length; j++) {
          const b = nodes[j];
          const dx = a.x - b.x;
          const dy = a.y - b.y;
          const dist = Math.hypot(dx, dy);
          if (dist >= LINK_DISTANCE) continue;
          const falloff = 1 - dist / LINK_DISTANCE;
          const alpha = falloff * falloff * 0.5 * chroma;
          ctx.strokeStyle = lineColor(alpha);
          ctx.beginPath();
          ctx.moveTo(a.x, a.y);
          ctx.lineTo(b.x, b.y);
          ctx.stroke();
          links.push({ a, b, falloff, seed: ((i * 7 + j * 13) % 100) / 100 });
        }
      }

      // 2. 光晕与内核：加法混合，重叠处自然提亮，接近视频里的电光感
      ctx.globalCompositeOperation = 'lighter';
      for (const n of nodes) {
        const glow = 0.5 + 0.5 * Math.sin(seconds * n.pulseSpeed + n.pulse);
        const haloRadius = n.radius * (3.6 + glow * 2.4);
        const halo = ctx.createRadialGradient(n.x, n.y, 0, n.x, n.y, haloRadius);
        halo.addColorStop(0, haloColor(70, (0.16 + 0.3 * glow) * chroma));
        halo.addColorStop(0.35, haloColor(58, (0.07 + 0.16 * glow) * chroma));
        halo.addColorStop(1, haloColor(50, 0));
        ctx.fillStyle = halo;
        ctx.beginPath();
        ctx.arc(n.x, n.y, haloRadius, 0, Math.PI * 2);
        ctx.fill();

        ctx.fillStyle = coreColor((0.5 + 0.5 * glow) * (0.45 + chroma * 0.9));
        ctx.beginPath();
        ctx.arc(n.x, n.y, n.radius * (0.8 + glow * 0.4), 0, Math.PI * 2);
        ctx.fill();
      }

      // 3. 沿连线游走的光点，模拟神经信号
      for (const link of links) {
        if (link.falloff < 0.45) continue;
        const speed = 0.08 + (link.seed % 3) * 0.035;
        const t = (seconds * speed + link.seed) % 1;
        const x = link.a.x + (link.b.x - link.a.x) * t;
        const y = link.a.y + (link.b.y - link.a.y) * t;
        const alpha = link.falloff * chroma * 0.85;
        const r = 1.5;
        const spark = ctx.createRadialGradient(x, y, 0, x, y, r * 4);
        spark.addColorStop(0, coreColor(alpha));
        spark.addColorStop(1, haloColor(55, 0));
        ctx.fillStyle = spark;
        ctx.beginPath();
        ctx.arc(x, y, r * 4, 0, Math.PI * 2);
        ctx.fill();
      }

      ctx.globalCompositeOperation = 'source-over';
    }

    function step(time) {
      if (document.hidden) {
        lastTime = time;
        rafId = requestAnimationFrame(step);
        return;
      }
      const dt = Math.min(0.05, (time - lastTime) / 1000 || 0);
      lastTime = time;

      for (const n of nodes) {
        n.x += n.vx * dt;
        n.y += n.vy * dt;
        if (n.x < -40) n.x = width + 40;
        if (n.x > width + 40) n.x = -40;
        if (n.y < -40) n.y = height + 40;
        if (n.y > height + 40) n.y = -40;
      }
      draw(time);
      rafId = requestAnimationFrame(step);
    }

    const observer = new ResizeObserver(resize);
    observer.observe(canvas);
    resize();

    if (!reducedMotion) rafId = requestAnimationFrame(step);

    return {
      destroy() {
        destroyed = true;
        cancelAnimationFrame(rafId);
        observer.disconnect();
      },
    };
  }

  window.NeuralBg = { init };

  // 自举：脚本位于 body 末尾，canvas 已在 DOM 中，可立即初始化
  function boot() {
    const canvas = document.querySelector('.neural-bg');
    if (canvas) init(canvas);
  }
  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
