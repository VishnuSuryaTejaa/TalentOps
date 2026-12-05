# Room bookings

A small Express service for booking meeting rooms.

- `src/time.js`: reading times and days from requests; opening hours and booking limits
- `src/rooms.js`: the rooms and how many people each one seats
- `src/bookings.js`: the booking rules, clashes, free times and the in-memory store
- `src/app.js`: the HTTP API (`createApp`) and its error handling
- `src/server.js`: starts the API on `PORT` (3000 by default)

Run the tests with `npm test` (Node's built-in test runner). Start the API with `npm start`.

Booking rules: times are UTC, like `2026-03-02T09:00:00Z`. A booking starts and ends on the quarter
hour, between 08:00 and 20:00 on one day, lasts at most four hours and can't be in the past. A meeting
can't have more attendees than the room has seats, and two bookings of a room can't overlap (one may
start the minute another ends). Every request that changes a booking says who's asking in the `X-User`
header; only the person who made a booking, or facilities, can cancel it.

```
POST   /bookings                      {room, start, end, title?, attendees?}  → 201 the booking
GET    /rooms/:room/bookings?date=…   a room's bookings that day, without who made them
GET    /rooms/:room/free?date=…       the free stretches of that day
DELETE /bookings/:id                  → 204
```
