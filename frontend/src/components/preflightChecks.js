import { useEffect, useState } from 'react';

/* The lobby's browser and screen checks (preflight.jsx shows them). */

export const MIN_CODING_WIDTH = 1024;    // narrower than this, the coding workspace gets cramped

/** "Chrome 131", "Safari 18", for the hiring team (a browser problem is easier to understand with it). */
export function browserName() {
  const brands = navigator.userAgentData?.brands || [];
  const known = ['Microsoft Edge', 'Google Chrome', 'Opera', 'Brave'].map(n => brands.find(b => b.brand === n)).find(Boolean);
  if (known) return `${known.brand.replace(/^(Google|Microsoft) /, '')} ${known.version}`;
  const ua = navigator.userAgent || '';
  const v = (re) => (ua.match(re) || [])[1] || '';
  if (/Edg\//.test(ua)) return `Edge ${v(/Edg\/(\d+)/)}`.trim();
  if (/Firefox\//.test(ua)) return `Firefox ${v(/Firefox\/(\d+)/)}`.trim();
  if (/Chrome\//.test(ua)) return `Chrome ${v(/Chrome\/(\d+)/)}`.trim();
  if (/Safari\//.test(ua)) return `Safari ${v(/Version\/(\d+)/)}`.trim();
  return 'Unknown browser';
}

/** The screens and the window, kept current while the lobby is open. `extended`: true, false, or null
    when the browser can't tell (only Chrome and Edge can). */
export function useDeviceChecks() {
  const read = () => ({
    extended: typeof window.screen?.isExtended === 'boolean' ? window.screen.isExtended : null,
    width: window.innerWidth,
    fullscreen: Boolean(document.fullscreenEnabled),
  });
  const [env, setEnv] = useState(read);
  useEffect(() => {
    const update = () => setEnv(read());
    window.addEventListener('resize', update);
    window.screen?.addEventListener?.('change', update);
    const timer = setInterval(update, 5000);       // a screen plugged in or out
    return () => { window.removeEventListener('resize', update); window.screen?.removeEventListener?.('change', update); clearInterval(timer); };
  }, []);
  return env;
}
