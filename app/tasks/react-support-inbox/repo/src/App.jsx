import { useCallback, useMemo, useState } from "react";
import { SearchBox } from "./components/SearchBox.jsx";
import { Tabs } from "./components/Tabs.jsx";
import { TicketList } from "./components/TicketList.jsx";
import { countByStatus, visibleTickets } from "./filters.js";

export default function App({ initialTickets }) {
  const [tickets, setTickets] = useState(initialTickets);
  const [tab, setTab] = useState("open");
  const [query, setQuery] = useState("");

  // The rows are memoised (TicketRow), so this keeps one identity for the app's lifetime.
  const setStatus = useCallback((id, status) => {
    setTickets((current) => current.map((t) => (t.id === id ? { ...t, status } : t)));
  }, []);

  const counts = useMemo(() => countByStatus(tickets), [tickets]);
  const shown = useMemo(() => visibleTickets(tickets, tab, query), [tickets, tab, query]);

  return (
    <main className="inbox">
      <h1>Support inbox</h1>
      <Tabs tab={tab} counts={counts} onChange={setTab} />
      <SearchBox value={query} onChange={setQuery} />
      <TicketList tickets={shown} onSetStatus={setStatus} />
    </main>
  );
}
