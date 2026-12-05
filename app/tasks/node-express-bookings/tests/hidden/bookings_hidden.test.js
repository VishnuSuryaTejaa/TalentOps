import assert from "node:assert/strict";
import { test } from "node:test";
import { at, stamp, startApp } from "../tests/helpers.js";

test("a meeting can start when the previous one ends", async (t) => {
  const api = await startApp();
  t.after(api.close);
  await api.book({ start: at("09:00"), end: at("10:00") });
  const res = await api.book({ start: at("10:00"), end: at("11:00") }, "ravi");
  assert.equal(res.status, 201);
});

test("a meeting can end when the next one starts", async (t) => {
  const api = await startApp();
  t.after(api.close);
  await api.book({ room: "cosmos", start: at("16:00"), end: at("17:00") });
  const res = await api.book({ room: "cosmos", start: at("15:00"), end: at("16:00") }, "ravi");
  assert.equal(res.status, 201);
});

test("a meeting larger than the room is refused", async (t) => {
  const api = await startApp();
  t.after(api.close);
  const res = await api.book({ room: "cosmos", start: at("09:00"), end: at("10:00"), attendees: 10 });
  assert.equal(res.status, 409);
  assert.deepEqual((await api.schedule("cosmos")).body.bookings, []);
});

test("a meeting that fills the room exactly is accepted", async (t) => {
  const api = await startApp();
  t.after(api.close);
  const res = await api.book({ room: "cosmos", start: at("09:00"), end: at("10:00"), attendees: 4 });
  assert.equal(res.status, 201);
});

test("the owner can still cancel after the schedule was viewed", async (t) => {
  const api = await startApp();
  t.after(api.close);
  const { body } = await api.book({ room: "borealis", start: at("14:00"), end: at("15:00") });
  await api.schedule("borealis");
  assert.equal((await api.cancel(body.id)).status, 204);
});

test("other people cannot cancel a booking", async (t) => {
  const api = await startApp();
  t.after(api.close);
  const { body } = await api.book({ start: at("09:00"), end: at("10:00") });
  assert.equal((await api.cancel(body.id, "ravi")).status, 403);
  assert.equal((await api.schedule()).body.bookings.length, 1);
});

test("facilities can cancel any booking", async (t) => {
  const api = await startApp();
  t.after(api.close);
  const { body } = await api.book({ start: at("09:00"), end: at("10:00") });
  assert.equal((await api.cancel(body.id, "facilities")).status, 204);
});

test("cancelling an unknown booking is not found", async (t) => {
  const api = await startApp();
  t.after(api.close);
  assert.equal((await api.cancel("999")).status, 404);
});

test("bookings start and end on the quarter hour", async (t) => {
  const api = await startApp();
  t.after(api.close);
  assert.equal((await api.book({ start: at("09:10"), end: at("10:00") })).status, 400);
  assert.equal((await api.book({ start: at("09:00"), end: at("09:50") })).status, 400);
});

test("bookings last at most four hours", async (t) => {
  const api = await startApp();
  t.after(api.close);
  assert.equal((await api.book({ start: at("09:00"), end: at("13:15") })).status, 400);
  assert.equal((await api.book({ start: at("09:00"), end: at("13:00") })).status, 201);
});

test("bookings in the past are refused", async (t) => {
  const api = await startApp({ now: () => new Date(at("12:00")) });
  t.after(api.close);
  assert.equal((await api.book({ start: at("11:00"), end: at("12:00") })).status, 400);
});

test("free times leave out the booked stretches", async (t) => {
  const api = await startApp();
  t.after(api.close);
  await api.book({ start: at("09:00"), end: at("10:00") });
  await api.book({ start: at("12:00"), end: at("13:30") }, "ravi");
  const res = await api.free();
  assert.deepEqual(res.body.free, [
    { start: stamp("08:00"), end: stamp("09:00") },
    { start: stamp("10:00"), end: stamp("12:00") },
    { start: stamp("13:30"), end: stamp("20:00") },
  ]);
});

test("times that aren't UTC timestamps are refused", async (t) => {
  const api = await startApp();
  t.after(api.close);
  assert.equal((await api.book({ start: "2026-03-02 09:00", end: at("10:00") })).status, 400);
  assert.equal((await api.book({ start: "2026-03-02T09:00:00+05:30", end: at("10:00") })).status, 400);
});
