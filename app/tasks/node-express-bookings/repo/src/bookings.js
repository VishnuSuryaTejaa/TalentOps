import { HttpError } from "./errors.js";
import { CLOSE_HOUR, MAX_MINUTES, OPEN_HOUR, SLOT_MINUTES, atHour, dayOf, minutesBetween, nextDay } from "./time.js";

// Two bookings clash when their times overlap. Times are half-open, so a meeting may start the
// minute another one ends.
export function overlaps(a, b) {
  return a.start < b.end && b.start < a.end;
}

function onTheQuarter(time) {
  return time.getUTCMinutes() % SLOT_MINUTES === 0 && time.getUTCSeconds() === 0 && time.getUTCMilliseconds() === 0;
}

// The rules a booking's times must follow; throws a 400 naming the first one broken.
export function checkTimes(start, end, now) {
  if (!(start < end)) throw new HttpError(400, "A booking must end after it starts.");
  if (!onTheQuarter(start) || !onTheQuarter(end)) throw new HttpError(400, "Bookings start and end on the quarter hour.");
  const day = dayOf(start);
  if (start < atHour(day, OPEN_HOUR) || end > atHour(day, CLOSE_HOUR)) {
    throw new HttpError(400, "Rooms can be booked between 08:00 and 20:00.");
  }
  if (minutesBetween(start, end) > MAX_MINUTES) throw new HttpError(400, "A booking can last at most four hours.");
  if (start < now) throw new HttpError(400, "That time has already passed.");
}

// Whether a room seats this many people.
export async function fits(rooms, roomId, attendees) {
  return attendees <= (await rooms.seats(roomId));
}

// The free stretches of a room's day between opening and closing time, given its bookings that day.
export function freeSlots(bookings, day) {
  const close = atHour(day, CLOSE_HOUR);
  const free = [];
  let from = atHour(day, OPEN_HOUR);
  for (const booking of [...bookings].sort((a, b) => a.start - b.start)) {
    if (booking.start > from) free.push({ start: from, end: booking.start });
    if (booking.end > from) from = booking.end;
  }
  if (from < close) free.push({ start: from, end: close });
  return free;
}

// Bookings kept in memory. The methods are async because a real deployment keeps them in a database.
export class BookingStore {
  #bookings = new Map();
  #nextId = 1;

  async add(booking) {
    const saved = { id: String(this.#nextId++), ...booking };
    this.#bookings.set(saved.id, saved);
    return saved;
  }

  async get(id) {
    return this.#bookings.get(String(id)) ?? null;
  }

  async remove(id) {
    return this.#bookings.delete(String(id));
  }

  async inRoom(room) {
    return [...this.#bookings.values()].filter((b) => b.room === room);
  }

  // A room's bookings on one UTC day, earliest first.
  async forDay(room, day) {
    const end = nextDay(day);
    return (await this.inRoom(room)).filter((b) => b.start < end && b.end > day).sort((a, b) => a.start - b.start);
  }
}
