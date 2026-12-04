import { useCallback, useEffect, useRef, useState } from 'react';

/* The workspace's event log (app/workspace/events.py): events are queued with the browser's time and
   sent in numbered batches every few seconds. A batch that fails is sent again under the same number,
   so the server never stores it twice; whatever is left goes out when the page is hidden or closed. */
const FLUSH_MS = 4000;
const BATCH = 400;
const LAST_BATCH = 50;          // what fits in a request the browser finishes after the page is gone
const QUEUE_LIMIT = 20000;

export function useRecorder(send, { recording }) {
  const queue = useRef([]);
  const seq = useRef(0);
  const sending = useRef(false);
  const [clientId] = useState(() => (globalThis.crypto?.randomUUID?.() || `c${Date.now()}${Math.random().toString(36).slice(2, 10)}`).slice(0, 40));

  const record = useCallback((event) => {
    if (!recording || queue.current.length >= QUEUE_LIMIT) return;
    queue.current.push({ t: Date.now(), ...event });
  }, [recording]);

  const flush = useCallback(async (closing = false) => {
    if (sending.current || !queue.current.length || !send) return;
    const events = queue.current.slice(0, closing ? LAST_BATCH : BATCH);
    const batch = { client_id: clientId, seq: seq.current + 1, sent_at: Date.now(), events };
    sending.current = true;
    try {
      await send(batch, closing);
      seq.current += 1;
      queue.current.splice(0, events.length);
    } catch (err) {
      // Refused for good (bad link, stage long over, invalid batch): drop it rather than block the rest.
      if ([403, 410, 413, 422].includes(err?.status)) { seq.current += 1; queue.current.splice(0, events.length); }
    } finally {
      sending.current = false;
    }
  }, [send, clientId]);

  useEffect(() => {
    const timer = setInterval(() => { flush(); }, FLUSH_MS);
    const onHide = () => {
      if (document.visibilityState === 'hidden') { record({ type: 'focus', state: 'hidden' }); flush(true); }
      else record({ type: 'focus', state: 'visible' });
    };
    const onBlur = () => record({ type: 'focus', state: 'blur' });
    const onFocus = () => record({ type: 'focus', state: 'focus' });
    const onLeave = () => flush(true);
    document.addEventListener('visibilitychange', onHide);
    window.addEventListener('blur', onBlur);
    window.addEventListener('focus', onFocus);
    window.addEventListener('pagehide', onLeave);
    return () => {
      clearInterval(timer);
      document.removeEventListener('visibilitychange', onHide);
      window.removeEventListener('blur', onBlur);
      window.removeEventListener('focus', onFocus);
      window.removeEventListener('pagehide', onLeave);
      flush(true);
    };
  }, [flush, record]);

  return { record, flush };
}
