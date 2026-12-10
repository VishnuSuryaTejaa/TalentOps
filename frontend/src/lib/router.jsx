import { useEffect, useState } from 'react';

/** Minimal history-based router (no dependency). */
export function navigate(to, { replace = false } = {}) {
  if (to === window.location.pathname + window.location.search) return;
  window.history[replace ? 'replaceState' : 'pushState']({}, '', to);
  window.dispatchEvent(new Event('popstate'));
  window.scrollTo(0, 0);
}

export function usePath() {
  const [path, setPath] = useState(window.location.pathname);
  useEffect(() => {
    const onPop = () => setPath(window.location.pathname);
    window.addEventListener('popstate', onPop);
    // A child may have navigated before this listener was attached (child effects run first).
    onPop();
    return () => window.removeEventListener('popstate', onPop);
  }, []);
  return path;
}

/** match('/manager/review/:id', '/manager/review/abc') → { id: 'abc' } | null */
export function match(pattern, path) {
  const p = pattern.split('/').filter(Boolean);
  const s = path.split('/').filter(Boolean);
  if (p.length !== s.length) return null;
  const params = {};
  for (let i = 0; i < p.length; i++) {
    if (p[i].startsWith(':')) params[p[i].slice(1)] = decodeURIComponent(s[i]);
    else if (p[i] !== s[i]) return null;
  }
  return params;
}

/* An in-app link. A caller's onClick runs first (the sidebar closes the phone menu with it); it can stop the
   navigation with preventDefault. It used to be spread after this handler and replaced it, so a link given
   any onClick, even an undefined one, reloaded the whole app. */
export function Link({ to, className, children, onClick, ...rest }) {
  return (
    <a
      href={to}
      className={className}
      {...rest}
      onClick={(e) => {
        onClick?.(e);
        if (e.defaultPrevented || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0 || rest.target) return;
        e.preventDefault();
        navigate(to);
      }}
    >
      {children}
    </a>
  );
}
