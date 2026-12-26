/** Three papers shuffling. With a `label` it also says what is going on. */
export default function Spinner({ label }) {
  const dots = (
    <span className="spinner" aria-hidden="true">
      <i />
      <i />
      <i />
    </span>
  );
  if (!label) return dots;
  return (
    <p className="loading" role="status">
      {dots}
      {label}
    </p>
  );
}
