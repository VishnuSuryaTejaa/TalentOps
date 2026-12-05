export function SearchBox({ value, onChange }) {
  return (
    <label className="search">
      Search
      <input type="search" value={value} placeholder="Subject or customer" onChange={(e) => onChange(e.target.value)} />
    </label>
  );
}
