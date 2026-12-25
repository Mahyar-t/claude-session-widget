// Everything drawn with dots: the context ring, the progress bars and the charts.
'use strict';
const INK = '#f3f0ea', GREY = '#a8a5a0', OFF = '#2f2f32', HOT = '#ff5a2b';

/** Size a canvas to its box. Returns its context, or null while it is hidden. */
function prepare(canvas) {
  const w = canvas.clientWidth, h = canvas.clientHeight, scale = devicePixelRatio;
  if (!w || !h) return null;
  canvas.width = Math.round(w * scale);
  canvas.height = Math.round(h * scale);
  const c = canvas.getContext('2d');
  c.setTransform(scale, 0, 0, scale, 0, 0);
  return Object.assign(c, { w, h });
}

function dot(c, x, y, r, color) {
  c.fillStyle = color;
  c.beginPath();
  c.arc(x, y, r, 0, 7);
  c.fill();
}

const DRAW = {
  /** Columns of dots, the newest at the right in orange. A wide chart has more columns, not larger dots. */
  columns(c, { values: all, slots: fewest }) {
    const slots = Math.max(fewest, Math.floor(c.w / 7.5)), values = all.slice(-slots), step = c.w / slots, rows = Math.max(3, Math.floor(c.h / step)), top = Math.max(...values, 1e-9);
    for (let i = 0; i < slots; i++) {
      const at = i - slots + values.length, value = values[at] || 0;
      const tall = value > top * 0.004 ? Math.max(1, Math.round(value / top * rows)) : 0;
      for (let y = 0; y < rows; y++) {
        dot(c, step * (i + 0.5), c.h - step * (y + 0.5), Math.min(2.2, step * 0.34), y >= tall ? OFF : at === values.length - 1 ? HOT : GREY);
      }
    }
  },

  /** A ring of ticks, filled clockwise from the top. */
  ring(c, { share }) {
    const ticks = 60, half = Math.min(c.w, c.h) / 2, lit = share > 0 ? Math.max(1, Math.round(share * ticks)) : 0;
    c.lineWidth = Math.max(1.6, half * 0.045);
    c.lineCap = 'round';
    for (let i = 0; i < ticks; i++) {
      const a = (i / ticks - 0.25) * Math.PI * 2, x = Math.cos(a), y = Math.sin(a);
      c.strokeStyle = i < lit ? share > 0.8 ? HOT : INK : '#444345';
      c.beginPath();
      c.moveTo(c.w / 2 + x * half * 0.78, c.h / 2 + y * half * 0.78);
      c.lineTo(c.w / 2 + x * half * 0.96, c.h / 2 + y * half * 0.96);
      c.stroke();
    }
  },

  /** Rows of dots, filled from the left. */
  meter(c, { share, hot }) {
    const n = Math.max(8, Math.floor(c.w / 6.5)), step = c.w / n, rows = Math.max(1, Math.round(c.h / step));
    const lit = share > 0 ? Math.max(1, Math.round(share * n)) : 0;
    for (let i = 0; i < n; i++) {
      for (let y = 0; y < rows; y++) dot(c, step * (i + 0.5), c.h / 2 + (y - (rows - 1) / 2) * step, step * 0.34, i < lit ? hot ? HOT : INK : OFF);
    }
  },
};

/** An empty canvas that knows what to draw. label says the same to a screen reader. */
function chart(kind, look, label, data) {
  const canvas = document.createElement('canvas');
  canvas.className = look;
  canvas.setAttribute('role', 'img');
  canvas.setAttribute('aria-label', label);
  canvas.dataset.chart = JSON.stringify([kind, data]);
  return canvas;
}

function drawAll() {
  for (const canvas of document.querySelectorAll('canvas[data-chart]')) {
    const [kind, data] = JSON.parse(canvas.dataset.chart), c = prepare(canvas);
    if (c) DRAW[kind](c, data);
  }
}
