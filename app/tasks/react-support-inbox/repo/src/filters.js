const PRIORITY_ORDER = { high: 0, medium: 1, low: 2 };

// Whether a ticket matches what's typed in the search box: its subject or its customer's name contains
// the text, whatever the case of the letters.
export function matches(ticket, query) {
  const text = query.trim().toLowerCase();
  return text === "" || ticket.subject.toLowerCase().includes(text) || ticket.customer.toLowerCase().includes(text);
}

// The tickets a tab ("open", "resolved" or "all") and a search show: the most urgent first, then the
// newest first.
export function visibleTickets(tickets, tab, query) {
  return tickets
    .filter((t) => (tab === "all" || t.status === tab) && matches(t, query))
    .sort((a, b) => PRIORITY_ORDER[a.priority] - PRIORITY_ORDER[b.priority] || b.created.localeCompare(a.created));
}

// How many tickets each tab holds.
export function countByStatus(tickets) {
  const counts = { open: 0, resolved: 0, all: tickets.length };
  for (const ticket of tickets) counts[ticket.status] += 1;
  return counts;
}
