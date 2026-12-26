import Spinner from "./Spinner.jsx";

/**
 * `variant` is "plain", "primary", "danger" or "text". For a link that looks like
 * a button, use `<Link className="button primary">`.
 * While `isBusy` it keeps its place and focus but does nothing.
 */
export default function Button({ variant = "plain", isBusy = false, onClick, children, ...props }) {
  return (
    <button
      type="button"
      className={variant === "text" ? "text-button" : `button ${variant}`}
      aria-disabled={isBusy || undefined}
      onClick={(event) => {
        if (isBusy) event.preventDefault();
        else onClick?.(event);
      }}
      {...props}
    >
      {isBusy && <Spinner />}
      {children}
    </button>
  );
}
