import express from "express";
import { BookingStore, checkTimes, fits, freeSlots, overlaps } from "./bookings.js";
import { HttpError } from "./errors.js";
import { RoomDirectory } from "./rooms.js";
import { parseDay, parseTime } from "./time.js";

const ADMINS = ["facilities"]; // may cancel anyone's booking

// What anyone may see of a booking: everything but who made it.
export function publicView(booking) {
  const view = { ...booking };
  delete view.user;
  return view;
}

// Who's asking, from the X-User header.
function caller(req) {
  const user = req.get("x-user");
  if (!user) throw new HttpError(401, "Say who you are in the X-User header.");
  return user;
}

async function findRoom(rooms, id) {
  const room = await rooms.get(id);
  if (!room) throw new HttpError(404, "There's no room with that name.");
  return room;
}

function requestedDay(req) {
  const day = parseDay(req.query.date);
  if (!day) throw new HttpError(400, "date must be a day like 2026-03-02.");
  return day;
}

// The API. `now` is the clock (tests set it); everything is kept in memory, per app.
export function createApp({ now = () => new Date(), rooms = new RoomDirectory(), store = new BookingStore() } = {}) {
  const app = express();
  app.use(express.json());

  app.post("/bookings", async (req, res) => {
    const user = caller(req);
    const body = req.body ?? {};
    const { room: roomId, title = "", attendees = 1 } = body;
    const room = await findRoom(rooms, roomId);
    const start = parseTime(body.start);
    const end = parseTime(body.end);
    if (!start || !end) throw new HttpError(400, "start and end must be UTC times like 2026-03-02T09:00:00Z.");
    if (!Number.isInteger(attendees) || attendees < 1) throw new HttpError(400, "attendees must be a whole number, 1 or more.");
    checkTimes(start, end, now());
    const fitsRoom = await fits(rooms, roomId, attendees);
    if (!fitsRoom) throw new HttpError(409, `${room.name} seats ${room.seats}.`);
    const clash = (await store.inRoom(roomId)).find((b) => overlaps(b, { start, end }));
    if (clash) throw new HttpError(409, "The room is already booked for part of that time.");
    const booking = await store.add({ room: roomId, start, end, title: String(title).slice(0, 120), attendees, user });
    res.status(201).json(booking);
  });

  app.get("/rooms/:room/bookings", async (req, res) => {
    await findRoom(rooms, req.params.room);
    const day = requestedDay(req);
    const bookings = await store.forDay(req.params.room, day);
    res.json({ room: req.params.room, date: req.query.date, bookings: bookings.map(publicView) });
  });

  app.get("/rooms/:room/free", async (req, res) => {
    await findRoom(rooms, req.params.room);
    const day = requestedDay(req);
    res.json({ room: req.params.room, date: req.query.date, free: freeSlots(await store.forDay(req.params.room, day), day) });
  });

  app.delete("/bookings/:id", async (req, res) => {
    const user = caller(req);
    const booking = await store.get(req.params.id);
    if (!booking) throw new HttpError(404, "There's no booking with that id.");
    if (booking.user !== user && !ADMINS.includes(user)) {
      throw new HttpError(403, "Only the person who made a booking can cancel it.");
    }
    await store.remove(booking.id);
    res.status(204).end();
  });

  app.use((req, res) => {
    res.status(404).json({ error: "Not found." });
  });

  // Express 5 sends what a route throws, and promises it returns that reject, to this handler.
  app.use((err, req, res, next) => {
    const status = err.status ?? err.statusCode ?? 500;
    if (status >= 500) console.error(err);
    res.status(status).json({ error: status >= 500 ? "Something went wrong on our side." : err.message });
  });

  return app;
}
