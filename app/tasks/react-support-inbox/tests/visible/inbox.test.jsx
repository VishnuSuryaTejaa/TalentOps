import { screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { SUBJECT, renderInbox, searchBox, shownSubjects, tab } from "./inbox.jsx";

test("the inbox opens on the open tickets, most urgent first", () => {
  renderInbox();
  expect(tab("Open").getAttribute("aria-selected")).toBe("true");
  expect(shownSubjects()).toEqual([SUBJECT.refund, SUBJECT.delivery, SUBJECT.password, SUBJECT.invoice]);
});

test("each tab shows how many tickets it holds", () => {
  renderInbox();
  expect(tab("Open").textContent).toBe("Open (4)");
  expect(tab("Resolved").textContent).toBe("Resolved (1)");
  expect(tab("All").textContent).toBe("All (5)");
});

test("switching tabs shows that tab's tickets", async () => {
  const user = renderInbox();
  await user.click(tab("Resolved"));
  expect(shownSubjects()).toEqual([SUBJECT.thanks]);
});

test("search finds tickets by subject or customer", async () => {
  const user = renderInbox();
  await user.type(searchBox(), "refund");
  expect(shownSubjects()).toEqual([SUBJECT.refund]);
  await user.clear(searchBox());
  await user.type(searchBox(), "Daniel");
  expect(shownSubjects()).toEqual([SUBJECT.password]);
});

test("a search with no matches says so", async () => {
  const user = renderInbox();
  await user.type(searchBox(), "zzz");
  expect(screen.getByText("No tickets here.")).toBeTruthy();
});

test("resolving a ticket moves it to the resolved tab", async () => {
  const user = renderInbox();
  await user.click(screen.getByRole("button", { name: `Resolve ${SUBJECT.refund}` }));
  expect(shownSubjects()).not.toContain(SUBJECT.refund);
  expect(tab("Open").textContent).toBe("Open (3)");
  expect(tab("Resolved").textContent).toBe("Resolved (2)");
});

test("a ticket's message opens and closes from its subject", async () => {
  const user = renderInbox();
  const subject = screen.getByRole("button", { name: SUBJECT.password });
  await user.click(subject);
  expect(screen.getByText(/reset link in the email/)).toBeTruthy();
  await user.click(subject);
  expect(screen.queryByText(/reset link in the email/)).toBeNull();
});
