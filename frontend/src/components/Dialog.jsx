import { useEffect, useId, useRef } from "react";

/**
 * A question over the page. Render it only while it is open. Escape calls `onClose`.
 * Put the buttons in `actions`, the safe one first: it gets the focus.
 */
export default function Dialog({ title, onClose, actions, children }) {
  const ref = useRef(null);
  const titleId = useId();

  useEffect(() => {
    const dialog = ref.current;
    const cameFrom = document.activeElement;
    // jsdom and very old browsers have no showModal.
    if (dialog.showModal) dialog.showModal();
    else dialog.setAttribute("open", "");
    dialog.querySelector(".button-row button")?.focus();
    return () => {
      dialog.close?.();
      if (cameFrom?.isConnected) cameFrom.focus?.();
    };
  }, []);

  return (
    <dialog
      ref={ref}
      className="dialog"
      aria-labelledby={titleId}
      onCancel={(event) => {
        event.preventDefault();
        onClose();
      }}
    >
      <h2 id={titleId}>{title}</h2>
      {children}
      <div className="button-row">{actions}</div>
    </dialog>
  );
}
