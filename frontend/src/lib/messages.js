/* Shared by the message pieces (components/messages.jsx, the inboxes, the Feedback button and the interview
   room's "Need help?"). The rules behind them are in app/services/threads.py. */

export const ROLE_LABEL = { recruiter: 'Recruiter', hiring_manager: 'Hiring manager', admin: 'Admin' };
export const TAGS = { report: ['Report', 'rose'], adjustment: ['Adjustment', 'violet'], technical: ['Site problem', 'amber'] };
export const RATING_LABEL = { 1: 'Very poor', 2: 'Poor', 3: 'Okay', 4: 'Good', 5: 'Very good' };
export const RATING_TONE = { 1: 'rose', 2: 'rose', 3: 'amber', 4: 'emerald', 5: 'emerald' };

// Fired after anything that changes a count (a reply, a status, a thread opened), so the navigation catches up.
export const MESSAGES_CHANGED = 'talentops:messages';
// Fired to open the staff Feedback dialog from any page.
export const OPEN_FEEDBACK = 'talentops:feedback';

// Whether the candidate has written from this interview room: only then can a reply arrive, so only then
// does the room check for one.
const wroteKey = (roomId) => `talentops.room.${roomId}.wrote`;
export function hasWritten(roomId) {
  try { return localStorage.getItem(wroteKey(roomId)) === '1'; } catch { return false; }
}
export function markWritten(roomId) {
  try { localStorage.setItem(wroteKey(roomId), '1'); } catch { /* private mode: the room checks while open */ }
}
