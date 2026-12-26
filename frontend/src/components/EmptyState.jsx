import Tray from "./Tray.jsx";

/** Nothing to show, said kindly. Put a button or link in `children` when there is a next step. */
export default function EmptyState({ title, children }) {
  return (
    <div className="empty">
      <Tray />
      <h2>{title}</h2>
      {children}
    </div>
  );
}
