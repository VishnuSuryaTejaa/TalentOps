import { TicketRow } from "./TicketRow.jsx";

export function TicketList({ tickets, onSetStatus }) {
  if (tickets.length === 0) return <p className="empty">No tickets here.</p>;
  return (
    <ul className="tickets" aria-label="Tickets">
      {tickets.map((ticket) => (
        <TicketRow key={ticket.id} ticket={ticket} onSetStatus={onSetStatus} />
      ))}
    </ul>
  );
}
