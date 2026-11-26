import React, { useEffect, useRef, useState } from 'react';

/* Signature visuals shared by the careers site, sign-in and interview room. */

const reduceMotion = () => typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;

/**
 * "Talent constellation": a slowly turning point cloud (a fibonacci sphere with
 * a soft equatorial band), a few highlighted nodes linked by thin lines and
 * annotated like survey flags. Drag to orbit. Pauses when off-screen, renders
 * one still frame for reduced motion.
 */
export function Constellation({ className = '', points = 1400, flags = [], tone = 'dark', speed = 1 }) {
  const ref = useRef(null);
  const flagsRef = useRef(flags);
  flagsRef.current = flags;

  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return undefined;
    const ctx = canvas.getContext('2d');
    let w = 0, h = 0, dpr = 1, raf = 0, visible = true;
    let rotY = 0.6, rotX = -0.32, velY = 0.0011 * speed, drag = null;

    // Geometry: sphere shell + denser ring band + loose dust.
    const P = [];
    const golden = Math.PI * (3 - Math.sqrt(5));
    for (let i = 0; i < points; i++) {
      const y = 1 - (i / (points - 1)) * 2;
      const r = Math.sqrt(1 - y * y);
      const t = golden * i;
      const jitter = 1 + (Math.random() - 0.5) * 0.06;
      P.push([Math.cos(t) * r * jitter, y * jitter, Math.sin(t) * r * jitter, Math.random()]);
    }
    for (let i = 0; i < points * 0.45; i++) {
      const a = Math.random() * Math.PI * 2;
      const rr = 1.28 + Math.random() * 0.34;
      P.push([Math.cos(a) * rr, (Math.random() - 0.5) * 0.06, Math.sin(a) * rr, Math.random()]);
    }
    for (let i = 0; i < points * 0.12; i++) {
      const v = [Math.random() - 0.5, Math.random() - 0.5, Math.random() - 0.5];
      const m = Math.hypot(...v) || 1, rr = 1.7 + Math.random() * 0.9;
      P.push([v[0] / m * rr, v[1] / m * rr, v[2] / m * rr, Math.random()]);
    }
    const anchors = [41, 233, 512, 777, 1010].map(i => i % points);

    const resize = () => {
      const rect = canvas.getBoundingClientRect();
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      w = rect.width; h = rect.height;
      canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };

    const ink = tone === 'dark';
    const dot = ink ? '236,232,223' : '22,22,19';
    const blue = '127,152,255';

    const project = (p) => {
      const cy = Math.cos(rotY), sy = Math.sin(rotY), cx = Math.cos(rotX), sx = Math.sin(rotX);
      const x1 = p[0] * cy - p[2] * sy, z1 = p[0] * sy + p[2] * cy;
      const y2 = p[1] * cx - z1 * sx, z2 = p[1] * sx + z1 * cx;
      const scale = Math.min(w, h) * 0.34, persp = 3.2 / (3.2 + z2);
      return [w / 2 + x1 * scale * persp, h / 2 + y2 * scale * persp, z2, persp];
    };

    const frame = () => {
      ctx.clearRect(0, 0, w, h);
      if (!drag) rotY += velY;
      // orbit rings (survey ellipses)
      ctx.lineWidth = 1;
      for (const [rr, a] of [[1.5, 0.10], [2.05, 0.06]]) {
        ctx.beginPath();
        for (let k = 0; k <= 96; k++) {
          const t = (k / 96) * Math.PI * 2;
          const [x, y] = project([Math.cos(t) * rr, 0, Math.sin(t) * rr]);
          k ? ctx.lineTo(x, y) : ctx.moveTo(x, y);
        }
        ctx.strokeStyle = `rgba(${dot},${a})`;
        ctx.setLineDash([2, 5]);
        ctx.stroke();
      }
      ctx.setLineDash([]);
      for (const p of P) {
        const [x, y, z, s] = project(p);
        const depth = (1 - z) / 2;
        const a = 0.16 + depth * 0.78 * (0.55 + p[3] * 0.45);
        const size = Math.min(1.9, (0.7 + depth * 0.9) * s);
        ctx.fillStyle = p[3] > 0.985 ? `rgba(${blue},${a + 0.2})` : `rgba(${dot},${a})`;
        ctx.fillRect(x, y, size, size);
      }
      // highlighted nodes + links + flags
      const pts = anchors.map(i => project(P[i]));
      ctx.strokeStyle = `rgba(${blue},.55)`;
      ctx.beginPath();
      pts.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
      ctx.stroke();
      const labels = flagsRef.current;
      ctx.font = '500 10px "JetBrains Mono", monospace';
      pts.forEach(([x, y, z], i) => {
        const front = z < 0.2;
        ctx.fillStyle = `rgba(${blue},${front ? 1 : 0.45})`;
        ctx.fillRect(x - 2.5, y - 2.5, 5, 5);
        ctx.strokeStyle = `rgba(${blue},${front ? 0.6 : 0.2})`;
        ctx.strokeRect(x - 6.5, y - 6.5, 13, 13);
        const label = labels[i];
        if (label && front && w > 520) {
          const lx = x + 14, ly = y - 16;
          ctx.beginPath(); ctx.moveTo(x + 6, y - 6); ctx.lineTo(lx, ly + 4); ctx.stroke();
          const tw = ctx.measureText(label).width + 14;
          ctx.fillStyle = ink ? 'rgba(11,11,10,.82)' : 'rgba(255,255,255,.9)';
          ctx.fillRect(lx, ly - 7, tw, 18);
          ctx.strokeStyle = `rgba(${blue},.5)`; ctx.strokeRect(lx + 0.5, ly - 6.5, tw - 1, 17);
          ctx.fillStyle = ink ? 'rgba(236,232,223,.92)' : 'rgba(22,22,19,.85)';
          ctx.fillText(label, lx + 7, ly + 5.5);
        }
      });
      if (visible && !reduceMotion()) raf = requestAnimationFrame(frame);
    };

    const onDown = (e) => { drag = { x: e.clientX, y: e.clientY, ry: rotY, rx: rotX }; canvas.setPointerCapture?.(e.pointerId); };
    const onMove = (e) => {
      if (!drag) return;
      rotY = drag.ry + (e.clientX - drag.x) * 0.006;
      rotX = Math.max(-1.1, Math.min(0.6, drag.rx + (e.clientY - drag.y) * 0.004));
      if (reduceMotion()) frame();
    };
    const onUp = () => { drag = null; };
    canvas.addEventListener('pointerdown', onDown);
    window.addEventListener('pointermove', onMove);
    window.addEventListener('pointerup', onUp);

    const io = new IntersectionObserver(([entry]) => {
      const was = visible; visible = entry.isIntersecting;
      if (visible && !was && !reduceMotion()) raf = requestAnimationFrame(frame);
    });
    io.observe(canvas);
    const ro = new ResizeObserver(() => { resize(); if (reduceMotion()) frame(); });
    ro.observe(canvas);
    resize();
    frame();
    return () => {
      cancelAnimationFrame(raf); io.disconnect(); ro.disconnect();
      canvas.removeEventListener('pointerdown', onDown);
      window.removeEventListener('pointermove', onMove);
      window.removeEventListener('pointerup', onUp);
    };
  }, [points, tone, speed]);

  return <canvas ref={ref} className={`block w-full h-full touch-none cursor-grab active:cursor-grabbing ${className}`} aria-hidden="true" />;
}

/** Vertical ruler with numbered ticks, like a technical drawing margin. */
export function Ruler({ count = 14, className = '', start = 0 }) {
  return (
    <div className={`pointer-events-none select-none flex flex-col justify-between font-mono text-[9px] ${className}`} aria-hidden="true">
      {Array.from({ length: count }, (_, i) => (
        <div key={i} className="flex items-center gap-1.5">
          <span className="w-2.5 h-px bg-current opacity-40" />
          {i % 2 === 0 && <span className="opacity-50">{String(start + i).padStart(2, '0')}</span>}
        </div>
      ))}
    </div>
  );
}

/** Adds `is-in` to `.reveal` children when they scroll into view. */
export function useReveal() {
  const ref = useRef(null);
  useEffect(() => {
    const root = ref.current;
    if (!root) return undefined;
    const els = root.querySelectorAll('.reveal');
    const io = new IntersectionObserver(entries => entries.forEach(e => {
      if (e.isIntersecting) { e.target.classList.add('is-in'); io.unobserve(e.target); }
    }), { rootMargin: '0px 0px -8% 0px' });
    els.forEach(el => io.observe(el));
    return () => io.disconnect();
  });
  return ref;
}

/** Text whose words fill from muted to full colour as the block scrolls through the viewport. */
export function ScrollFillText({ text, className = '', muted = 'rgba(236,232,223,.22)', solid = '#ece8df' }) {
  const ref = useRef(null);
  const [progress, setProgress] = useState(reduceMotion() ? 1 : 0);
  useEffect(() => {
    if (reduceMotion()) return undefined;
    let raf = 0;
    const onScroll = () => {
      cancelAnimationFrame(raf);
      raf = requestAnimationFrame(() => {
        const el = ref.current; if (!el) return;
        const r = el.getBoundingClientRect(), vh = window.innerHeight;
        setProgress(Math.max(0, Math.min(1, (vh * 0.85 - r.top) / (r.height + vh * 0.35))));
      });
    };
    onScroll();
    window.addEventListener('scroll', onScroll, { passive: true });
    window.addEventListener('resize', onScroll);
    return () => { cancelAnimationFrame(raf); window.removeEventListener('scroll', onScroll); window.removeEventListener('resize', onScroll); };
  }, []);
  const words = text.split(' ');
  const lit = Math.round(progress * words.length);
  return (
    <p ref={ref} className={className} aria-label={text}>
      {words.map((w, i) => (
        <span key={i} aria-hidden="true" style={{ color: i < lit ? solid : muted, transition: 'color .35s ease' }}>{w}{i < words.length - 1 ? ' ' : ''}</span>
      ))}
    </p>
  );
}

/** HH:MM:SS clock in mono, ticking each second. */
export function LiveClock({ className = '', withZone = true }) {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => { const t = setInterval(() => setNow(new Date()), 1000); return () => clearInterval(t); }, []);
  const zone = withZone ? Intl.DateTimeFormat(undefined, { timeZoneName: 'short' }).formatToParts(now).find(p => p.type === 'timeZoneName')?.value : '';
  return <span className={`font-mono tabular-nums ${className}`}>{now.toLocaleTimeString(undefined, { hour12: false })}{zone ? ` ${zone}` : ''}</span>;
}

/** Superscript index like "Platform⁰²" used in nav and section labels. */
export const Sup = ({ children, className = '' }) => <sup className={`font-mono text-[0.62em] font-normal tracking-normal opacity-60 ml-0.5 ${className}`}>{children}</sup>;

/** Two-digit index: 1 → "01". */
export const idx = (n) => String(n).padStart(2, '0');

/** Square brand mark: an ink tile with a signal notch. */
export function BrandMark({ size = 28, tone = 'dark' }) {
  const bg = tone === 'dark' ? '#ece8df' : '#0b0b0a';
  const fg = tone === 'dark' ? '#0b0b0a' : '#ece8df';
  return (
    <svg width={size} height={size} viewBox="0 0 28 28" aria-hidden="true">
      <rect width="28" height="28" rx="6" fill={bg} />
      <path d="M8 9h12M14 9v11" stroke={fg} strokeWidth="2.4" strokeLinecap="square" />
      <rect x="18" y="17" width="4" height="4" fill="#f45f27" />
    </svg>
  );
}
