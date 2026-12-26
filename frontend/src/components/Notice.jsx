import Button from "./Button.jsx";

/**
 * A message beside the thing it is about. Errors interrupt, the rest wait.
 * `tone` is "info", "good" or "error". `onRetry` adds a "Try again" button.
 */
export default function Notice({ tone = "info", title, onRetry, children }) {
  return (
    <div className="notice" data-tone={tone} role={tone === "error" ? "alert" : "status"}>
      {title && <strong>{title}</strong>}
      {children && <div>{children}</div>}
      {onRetry && <Button onClick={onRetry}>Try again</Button>}
    </div>
  );
}
