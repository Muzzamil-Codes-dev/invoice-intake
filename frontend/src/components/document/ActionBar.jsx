import { useEffect, useRef } from "react";

import Button from "../Button.jsx";

const SHOWN = 3;
export const NEEDS_ID = "still-needed";

/** Tell the page how high the bar is, so the browser keeps the field in focus clear of it. */
function useBarHeight(bar) {
  useEffect(() => {
    if (!window.ResizeObserver) return undefined;
    const root = document.documentElement;
    const observer = new ResizeObserver(() => {
      root.style.setProperty("--doc-bar-height", `${bar.current?.offsetHeight ?? 0}px`);
    });
    observer.observe(bar.current);
    return () => {
      observer.disconnect();
      root.style.removeProperty("--doc-bar-height");
    };
  }, [bar]);
}

function goTo(id) {
  document.getElementById(id)?.focus();
}

/**
 * The buttons, always in reach at the bottom of the window. Above them is what a person
 * still has to do, each a way to get there. `status` replaces that list, such as "Checking".
 * `message` is for something that went wrong.
 */
export default function ActionBar({ needs = [], status = null, message = null, children }) {
  const bar = useRef(null);
  useBarHeight(bar);
  const more = needs.length - SHOWN;

  return (
    <div className="doc-bar" ref={bar} role="group" aria-label="Decide">
      {message}
      <div className="doc-bar-row">
        <div className="doc-needs" id={NEEDS_ID}>
          {status}
          {!status &&
            needs.slice(0, SHOWN).map(({ text, target }) => (
              <Button key={text} variant="text" onClick={() => goTo(target)}>
                {text}
              </Button>
            ))}
          {!status && more > 0 && <span className="quiet">and {more} more</span>}
        </div>
        <div className="button-row">{children}</div>
      </div>
    </div>
  );
}
