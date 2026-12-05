import { createApp } from "../src/app.js";

export const MONDAY = "2026-03-02";

// A UTC time on a day: at("09:30") → "2026-03-02T09:30:00Z".
export function at(time, day = MONDAY) {
  return `${day}T${time}:00Z`;
}

// The same time as the API writes it back: stamp("09:30") → "2026-03-02T09:30:00.000Z".
export function stamp(time, day = MONDAY) {
  return `${day}T${time}:00.000Z`;
}

// Starts the API on a free port, with its clock at 07:00 UTC on Monday 2 March 2026, and returns a small
// client for it. Call close() when the test is done (t.after(api.close)).
export async function startApp(options = {}) {
  const app = createApp({ now: () => new Date(at("07:00")), ...options });
  const server = await new Promise((resolve) => {
    const s = app.listen(0, "127.0.0.1", () => resolve(s));
  });
  const base = `http://127.0.0.1:${server.address().port}`;

  async function call(method, path, { body, user } = {}) {
    const headers = {};
    if (body !== undefined) headers["content-type"] = "application/json";
    if (user) headers["x-user"] = user;
    const res = await fetch(base + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
    const text = await res.text();
    return { status: res.status, body: text ? JSON.parse(text) : null };
  }

  return {
    call,
    book: (fields, user = "asha") => call("POST", "/bookings", { body: { room: "atlas", title: "Sync", ...fields }, user }),
    schedule: (room = "atlas", day = MONDAY) => call("GET", `/rooms/${room}/bookings?date=${day}`),
    free: (room = "atlas", day = MONDAY) => call("GET", `/rooms/${room}/free?date=${day}`),
    cancel: (id, user = "asha") => call("DELETE", `/bookings/${id}`, { user }),
    close: () => new Promise((resolve) => server.close(resolve)),
  };
}
