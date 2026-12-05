import { screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { SUBJECT, renderInbox, searchBox, shownSubjects, tab } from "../tests/inbox.jsx";

test("search matches whatever the case of the letters typed", async () => {
  const user = renderInbox();
  await user.type(searchBox(), "REFUND");
  expect(shownSubjects()).toEqual([SUBJECT.refund]);
  await user.clear(searchBox());
  await user.type(searchBox(), "Delivery");
  expect(shownSubjects()).toEqual([SUBJECT.delivery]);
});

test("an open message stays with its ticket when another ticket is resolved", async () => {
  const user = renderInbox();
  await user.click(screen.getByRole("button", { name: SUBJECT.password }));
  await user.click(screen.getByRole("button", { name: `Resolve ${SUBJECT.delivery}` }));
  expect(screen.getByText(/reset link in the email/)).toBeTruthy();
  expect(screen.queryByText(/missing a digit/)).toBeNull();
});

test("resolving two tickets in a row keeps both resolved", async () => {
  const user = renderInbox();
  await user.click(screen.getByRole("button", { name: `Resolve ${SUBJECT.refund}` }));
  await user.click(screen.getByRole("button", { name: `Resolve ${SUBJECT.delivery}` }));
  expect(shownSubjects()).toEqual([SUBJECT.password, SUBJECT.invoice]);
  expect(tab("Resolved").textContent).toBe("Resolved (3)");
});

test("a resolved ticket can be reopened", async () => {
  const user = renderInbox();
  await user.click(tab("Resolved"));
  await user.click(screen.getByRole("button", { name: `Reopen ${SUBJECT.thanks}` }));
  expect(tab("Open").textContent).toBe("Open (5)");
  expect(screen.getByText("No tickets here.")).toBeTruthy();
});

test("search also looks at the customer's name", async () => {
  const user = renderInbox();
  await user.type(searchBox(), "okafor");
  expect(shownSubjects()).toEqual([SUBJECT.password]);
});

test("the all tab lists every ticket, most urgent first and newest first", async () => {
  const user = renderInbox();
  await user.click(tab("All"));
  expect(shownSubjects()).toEqual([SUBJECT.refund, SUBJECT.delivery, SUBJECT.password, SUBJECT.invoice, SUBJECT.thanks]);
});

test("the search applies within the chosen tab", async () => {
  const user = renderInbox();
  await user.click(tab("Resolved"));
  await user.type(searchBox(), "refund");
  expect(shownSubjects()).toEqual([]);
  await user.click(tab("All"));
  expect(shownSubjects()).toEqual([SUBJECT.refund]);
});
