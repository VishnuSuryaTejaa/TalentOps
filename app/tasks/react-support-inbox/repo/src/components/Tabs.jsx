const LABELS = { open: "Open", resolved: "Resolved", all: "All" };

export function Tabs({ tab, counts, onChange }) {
  return (
    <div className="tabs" role="tablist" aria-label="Ticket status">
      {Object.entries(LABELS).map(([key, label]) => (
        <button key={key} role="tab" aria-selected={tab === key} onClick={() => onChange(key)}>
          {label} ({counts[key]})
        </button>
      ))}
    </div>
  );
}
