import assert from "node:assert/strict";
import { test } from "node:test";
import { at, stamp, startApp } from "../tests/helpers.js";

function move(api, id, fields, user = "asha") {
  return api.call("PATCH", `/bookings/${id}`, { body: fields, user });
}

test("the owner can move a booking to a free time", async (t) => {
  const api = await startApp();
  t.after(api.close);
  const { body } = await api.book({ start: at("09:00"), end: at("10:00"), title: "Planning" });
  const res = await move(api, body.id, { start: at("15:00"), end: at("16:30") });
  assert.equal(res.status, 200);
  assert.equal(res.body.start, stamp("15:00"));
  assert.equal(res.body.end, stamp("16:30"));
  assert.equal(res.body.title, "Planning");
  const listed = (await api.schedule()).body.bookings;
  assert.deepEqual(listed.map((b) => [b.start, b.end]), [[stamp("15:00"), stamp("16:30")]]);
});

test("a booking can move to a time that overlaps its old one", async (t) => {
  const api = await startApp();
  t.after(api.close);
  const { body } = await api.book({ start: at("09:00"), end: at("10:00") });
  const res = await move(api, body.id, { start: at("09:30"), end: at("10:30") });
  assert.equal(res.status, 200);
});

test("only the person who made a booking can move it", async (t) => {
  const api = await startApp();
  t.after(api.close);
  const { body } = await api.book({ start: at("09:00"), end: at("10:00") });
  assert.equal((await move(api, body.id, { start: at("11:00"), end: at("12:00") }, "ravi")).status, 403);
  assert.equal((await move(api, body.id, { start: at("11:00"), end: at("12:00") }, "facilities")).status, 200);
});

test("a booking cannot move onto another booking", async (t) => {
  const api = await startApp();
  t.after(api.close);
  const { body } = await api.book({ start: at("09:00"), end: at("10:00") });
  await api.book({ start: at("12:00"), end: at("13:00") }, "ravi");
  assert.equal((await move(api, body.id, { start: at("12:30"), end: at("13:30") })).status, 409);
});

test("a moved booking still follows the booking rules", async (t) => {
  const api = await startApp();
  t.after(api.close);
  const { body } = await api.book({ start: at("09:00"), end: at("10:00") });
  assert.equal((await move(api, body.id, { start: at("11:00"), end: at("10:30") })).status, 400);
  assert.equal((await move(api, body.id, { start: at("19:00"), end: at("21:00") })).status, 400);
  assert.equal((await move(api, body.id, { start: "noon", end: at("13:00") })).status, 400);
});

test("the old time is free once a booking moves", async (t) => {
  const api = await startApp();
  t.after(api.close);
  const { body } = await api.book({ start: at("09:00"), end: at("10:00") });
  await move(api, body.id, { start: at("15:00"), end: at("16:00") });
  assert.equal((await api.book({ start: at("09:00"), end: at("10:00") }, "ravi")).status, 201);
});

test("moving an unknown booking is not found", async (t) => {
  const api = await startApp();
  t.after(api.close);
  assert.equal((await move(api, "999", { start: at("09:00"), end: at("10:00") })).status, 404);
});

test("moving a booking needs to say who is asking", async (t) => {
  const api = await startApp();
  t.after(api.close);
  const { body } = await api.book({ start: at("09:00"), end: at("10:00") });
  assert.equal((await api.call("PATCH", `/bookings/${body.id}`, { body: { start: at("11:00"), end: at("12:00") } })).status, 401);
});
