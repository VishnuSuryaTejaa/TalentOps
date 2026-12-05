import { screen } from "@testing-library/react";
import { expect, test } from "vitest";
import { SUBJECT, renderInbox, searchBox, shownSubjects, tab } from "../tests/inbox.jsx";

const checkbox = (subject) => screen.getByRole("checkbox", { name: `Select ${subject}` });
const resolveSelected = () => screen.getByRole("button", { name: /^Resolve selected/ });
const selectAll = () => screen.getByRole("checkbox", { name: "Select all shown" });

test("each ticket in the list has a checkbox to select it", () => {
  renderInbox();
  for (const subject of [SUBJECT.refund, SUBJECT.delivery, SUBJECT.password, SUBJECT.invoice]) {
    expect(checkbox(subject).checked).toBe(false);
  }
});

test("the button counts the selected tickets and is disabled when none are", async () => {
  const user = renderInbox();
  expect(resolveSelected().textContent).toBe("Resolve selected (0)");
  expect(resolveSelected().disabled).toBe(true);
  await user.click(checkbox(SUBJECT.refund));
  await user.click(checkbox(SUBJECT.invoice));
  expect(resolveSelected().textContent).toBe("Resolve selected (2)");
  expect(resolveSelected().disabled).toBe(false);
});

test("resolve selected resolves every selected ticket", async () => {
  const user = renderInbox();
  await user.click(checkbox(SUBJECT.refund));
  await user.click(checkbox(SUBJECT.password));
  await user.click(resolveSelected());
  expect(shownSubjects()).toEqual([SUBJECT.delivery, SUBJECT.invoice]);
  expect(tab("Resolved").textContent).toBe("Resolved (3)");
});

test("nothing stays selected after resolving", async () => {
  const user = renderInbox();
  await user.click(checkbox(SUBJECT.refund));
  await user.click(resolveSelected());
  expect(resolveSelected().textContent).toBe("Resolve selected (0)");
  expect(resolveSelected().disabled).toBe(true);
  expect(checkbox(SUBJECT.delivery).checked).toBe(false);
});

test("select all shown selects only the tickets the list shows", async () => {
  const user = renderInbox();
  await user.type(searchBox(), "refund");
  await user.click(selectAll());
  expect(resolveSelected().textContent).toBe("Resolve selected (1)");
  await user.clear(searchBox());
  expect(checkbox(SUBJECT.refund).checked).toBe(true);
  expect(checkbox(SUBJECT.delivery).checked).toBe(false);
});

test("unchecking select all clears the selection", async () => {
  const user = renderInbox();
  await user.click(selectAll());
  expect(resolveSelected().textContent).toBe("Resolve selected (4)");
  await user.click(selectAll());
  expect(resolveSelected().textContent).toBe("Resolve selected (0)");
});
