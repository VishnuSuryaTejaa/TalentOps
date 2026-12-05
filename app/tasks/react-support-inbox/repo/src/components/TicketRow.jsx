import { memo, useState } from "react";

// One ticket in the list. Clicking its subject opens or closes its message.
export const TicketRow = memo(function TicketRow({ ticket, onSetStatus }) {
  const [open, setOpen] = useState(false);
  const resolved = ticket.status === "resolved";
  return (
    <li className={`ticket ${ticket.priority}`}>
      <button className="subject" aria-expanded={open} onClick={() => setOpen(!open)}>
        {ticket.subject}
      </button>
      <span className="customer">{ticket.customer}</span>
      <span className="priority">{ticket.priority}</span>
      <button
        aria-label={`${resolved ? "Reopen" : "Resolve"} ${ticket.subject}`}
        onClick={() => onSetStatus(ticket.id, resolved ? "open" : "resolved")}
      >
        {resolved ? "Reopen" : "Resolve"}
      </button>
      {open && <p className="message">{ticket.message}</p>}
    </li>
  );
});
