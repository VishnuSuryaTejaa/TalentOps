import { useEffect, useMemo, useRef } from 'react';
import { useRecorder } from './workspace/recorder';
import { integrityEvents } from './workspace/clients';

/* The integrity monitor on the candidate's page (app/rooms/integrity.py, docs/INTERVIEW_V2_PLAN.md §6).
   What it notes, and the lobby tells the candidate so before they agree (integrity.jsx): leaving the
   page or the window, a second screen, and in the coding exercise leaving full screen. The editor's
   pastes are in the coding stage's own log. No camera, no screen recording, nothing about what else
   is open. */

const SCREEN_CHECK_MS = 60_000;

/** Records the page's integrity events while the interview runs; returns `record` for the full-screen gate. */
export function useIntegrity(roomId, { live }) {
  const send = useMemo(() => integrityEvents(roomId), [roomId]);
  const { record } = useRecorder(send, { recording: live });   // leaving the page and the window, as they happen

  // The state the page starts in (the interview starting, or a reload in the middle of it), so an
  // absence an earlier page left open is closed here and one already under way is counted.
  useEffect(() => {
    if (!live) return;
    record({ type: 'focus', state: document.visibilityState === 'hidden' ? 'hidden' : 'visible' });
    record({ type: 'focus', state: document.hasFocus() ? 'focus' : 'blur' });
  }, [live, record]);

  // A second screen: Chrome and Edge say whether the display extends to another screen (others can't tell).
  const screen = useRef(undefined);
  useEffect(() => {
    if (!live) return undefined;
    screen.current = undefined;
    const check = () => {
      const extended = typeof window.screen?.isExtended === 'boolean' ? window.screen.isExtended : null;
      if (extended !== screen.current) { screen.current = extended; record({ type: 'screen', extended }); }
    };
    check();
    const timer = setInterval(check, SCREEN_CHECK_MS);
    window.screen?.addEventListener?.('change', check);
    return () => { clearInterval(timer); window.screen?.removeEventListener?.('change', check); };
  }, [live, record]);

  return record;
}
