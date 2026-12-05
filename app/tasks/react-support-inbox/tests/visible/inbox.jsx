import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import App from "../src/App.jsx";
import { TICKETS } from "../src/data.js";

// Renders the inbox with the sample tickets (or others) and returns a user to click and type with.
export function renderInbox(tickets = TICKETS) {
  const user = userEvent.setup();
  render(<App initialTickets={tickets} />);
  return user;
}

// The subjects of the tickets the list shows, top to bottom.
export function shownSubjects() {
  const list = screen.queryByRole("list", { name: "Tickets" });
  if (!list) return [];
  return within(list).getAllByRole("listitem").map((row) => within(row).getAllByRole("button")[0].textContent);
}

export function tab(name) {
  return screen.getByRole("tab", { name: new RegExp(`^${name} \\(`) });
}

export function searchBox() {
  return screen.getByRole("searchbox");
}

export const SUBJECT = {
  refund: "Refund request for order 4471",
  password: "Can't reset my password",
  invoice: "Invoice shows the wrong GST number",
  delivery: "Delivery stuck at the warehouse",
  thanks: "Thanks for the quick help!",
};
