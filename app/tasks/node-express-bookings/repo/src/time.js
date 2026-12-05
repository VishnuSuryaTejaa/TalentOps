export const OPEN_HOUR = 8; // rooms can be booked from 08:00 …
export const CLOSE_HOUR = 20; // … until 20:00, UTC
export const SLOT_MINUTES = 15; // bookings start and end on the quarter hour
export const MAX_MINUTES = 4 * 60; // and last at most four hours

const HOUR_MS = 60 * 60 * 1000;
const TIME = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d{1,3})?)?Z$/;
const DAY = /^\d{4}-\d{2}-\d{2}$/;

// A UTC time from a request ("2026-03-02T09:00:00Z"), or null when it isn't one.
export function parseTime(value) {
  if (typeof value !== "string" || !TIME.test(value)) return null;
  const time = new Date(value);
  return Number.isNaN(time.getTime()) ? null : time;
}

// A day from a request ("2026-03-02") as its midnight UTC, or null when it isn't a real day.
export function parseDay(value) {
  if (typeof value !== "string" || !DAY.test(value)) return null;
  const day = new Date(`${value}T00:00:00Z`);
  return Number.isNaN(day.getTime()) || day.toISOString().slice(0, 10) !== value ? null : day;
}

// Midnight UTC of the day a time falls on.
export function dayOf(time) {
  return new Date(Date.UTC(time.getUTCFullYear(), time.getUTCMonth(), time.getUTCDate()));
}

export function atHour(day, hour) {
  return new Date(day.getTime() + hour * HOUR_MS);
}

export function nextDay(day) {
  return atHour(day, 24);
}

export function minutesBetween(start, end) {
  return (end.getTime() - start.getTime()) / 60000;
}
