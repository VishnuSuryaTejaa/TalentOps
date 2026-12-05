# Support inbox

A small React app where support agents work through customer tickets.

- `src/App.jsx`: the inbox: the tickets' state, the tab and the search, and how a ticket's status changes
- `src/filters.js`: which tickets a tab and a search show, in what order, and the count on each tab
- `src/components/`: the tabs, the search box, the ticket list and one ticket's row
- `src/data.js`: the sample tickets the inbox starts with

Run the tests with `npm test` (Vitest with React Testing Library). Start it with `npm run dev`.

Inbox rules: the Open tab is shown first. Each tab shows how many tickets it holds. The list shows the
most urgent tickets first (high, medium, low), and the newest first among equal ones. The search box
matches a ticket's subject or customer name, whatever the case of the letters typed. Clicking a ticket's
subject opens or closes its message; Resolve and Reopen move it between the tabs.
