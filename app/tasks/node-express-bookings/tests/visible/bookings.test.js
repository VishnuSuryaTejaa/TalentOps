import assert from "node:assert/strict";
import { test } from "node:test";
import { at, stamp, startApp } from "./helpers.js";

test("a booking in a free slot is confirmed", async (t) => {
  const api = await startApp();
  t.after(api.close);
  const res = await api.book({ start: at("09:00"), end: at("10:00"), title: "Planning" });
  assert.equal(res.status, 201);
  assert.equal(res.body.room, "atlas");
  assert.equal(res.body.start, stamp("09:00"));
  assert.equal(res.body.end, stamp("10:00"));
  assert.equal(res.body.user, "asha");
  assert.ok(res.body.id);
});

test("a booking that overlaps another one is refused", async (t) => {
  const api = await startApp();
  t.after(api.close);
  await api.book({ start: at("09:00"), end: at("10:00") });
  const res = await api.book({ start: at("09:30"), end: at("10:30") }, "ravi");
  assert.equal(res.status, 409);
});

test("back-to-back meetings in one room are fine", async (t) => {
  const api = await startApp();
  t.after(api.close);
  await api.book({ start: at("13:00"), end: at("14:00") });
  const res = await api.book({ start: at("14:00"), end: at("15:00") }, "ravi");
  assert.equal(res.status, 201);
});

test("the same time in another room is fine", async (t) => {
  const api = await startApp();
  t.after(api.close);
  await api.book({ start: at("09:00"), end: at("10:00") });
  const res = await api.book({ room: "borealis", start: at("09:00"), end: at("10:00") }, "ravi");
  assert.equal(res.status, 201);
});

test("a booking must end after it starts", async (t) => {
  const api = await startApp();
  t.after(api.close);
  const res = await api.book({ start: at("10:00"), end: at("09:00") });
  assert.equal(res.status, 400);
});

test("bookings must be within opening hours", async (t) => {
  const api = await startApp();
  t.after(api.close);
  assert.equal((await api.book({ start: at("07:30"), end: at("08:30") })).status, 400);
  assert.equal((await api.book({ start: at("19:30"), end: at("20:30") })).status, 400);
});

test("unknown rooms are refused", async (t) => {
  const api = await startApp();
  t.after(api.close);
  const res = await api.book({ room: "zephyr", start: at("09:00"), end: at("10:00") });
  assert.equal(res.status, 404);
});

test("a booking must say who is making it", async (t) => {
  const api = await startApp();
  t.after(api.close);
  const res = await api.call("POST", "/bookings", { body: { room: "atlas", start: at("09:00"), end: at("10:00") } });
  assert.equal(res.status, 401);
});

test("the schedule lists a room's bookings in time order without who made them", async (t) => {
  const api = await startApp();
  t.after(api.close);
  await api.book({ start: at("11:00"), end: at("12:00"), title: "Later" });
  await api.book({ start: at("09:00"), end: at("10:00"), title: "Earlier" }, "ravi");
  const res = await api.schedule();
  assert.equal(res.status, 200);
  assert.deepEqual(res.body.bookings.map((b) => b.title), ["Earlier", "Later"]);
  assert.ok(res.body.bookings.every((b) => !("user" in b)));
});

test("the owner can cancel a booking", async (t) => {
  const api = await startApp();
  t.after(api.close);
  const { body } = await api.book({ start: at("09:00"), end: at("10:00") });
  assert.equal((await api.cancel(body.id)).status, 204);
  assert.deepEqual((await api.schedule()).body.bookings, []);
});
