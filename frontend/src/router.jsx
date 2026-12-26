import { useEffect, useRef, useSyncExternalStore } from "react";

const listeners = new Set();
let hasNavigated = false;
let shownUrl = window.location.pathname + window.location.search;

// A page with unsaved changes can ask before it is left (useLeaveGuard).
const guards = new Set();
let heldLeave = null;

// Counts the history entries, so a held Back or Forward can be undone and done again.
let position = window.history.state?.position ?? 0;
let isSteppingBack = false;
let isAllowed = false;

const tell = () => listeners.forEach((listener) => listener());
const pathOf = (url) => new URL(url, window.location.href).pathname;
const leavesPage = (url) => pathOf(url) !== pathOf(shownUrl);

function showLocation() {
  const isNewPage = leavesPage(window.location.href);
  shownUrl = window.location.pathname + window.location.search;
  if (isNewPage) {
    // Let go of the old control so the new view can take focus (useViewFocus).
    hasNavigated = true;
    document.activeElement?.blur();
  }
  tell();
  return isNewPage;
}

function hold(leave) {
  heldLeave = leave;
  tell();
}

window.addEventListener("popstate", (event) => {
  const next = event.state?.position ?? 0;
  const step = next - position;
  position = next;
  if (isSteppingBack) {
    isSteppingBack = false;
    return;
  }
  if (guards.size > 0 && !isAllowed && step !== 0 && leavesPage(window.location.href)) {
    // The browser has already moved, so step back and ask first.
    isSteppingBack = true;
    window.history.go(-step);
    hold(() => {
      isAllowed = true;
      window.history.go(step);
    });
    return;
  }
  isAllowed = false;
  showLocation();
});

window.addEventListener("beforeunload", (event) => {
  if (guards.size > 0) event.preventDefault();
});

function move(url) {
  position += 1;
  window.history.pushState({ position }, "", url);
  if (showLocation()) window.scrollTo({ top: 0, behavior: "instant" });
}

/** Go to another page. `force` skips the question about unsaved changes, such as after saving. */
export function navigate(url, { force = false } = {}) {
  if (guards.size > 0 && !force && leavesPage(url)) hold(() => move(url));
  else move(url);
}

function subscribe(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** The current path and query, updated on every navigation. */
export function useUrl() {
  const url = useSyncExternalStore(subscribe, () => shownUrl);
  return new URL(url, window.location.origin);
}

/** Ask before leaving this page while `isActive`. The app shows the question itself. */
export function useLeaveGuard(isActive) {
  useEffect(() => {
    if (!isActive) return undefined;
    const guard = {};
    guards.add(guard);
    return () => guards.delete(guard);
  }, [isActive]);
}

/** For the app's own dialog: whether someone is trying to leave, and the two answers. */
export function useHeldLeave() {
  const held = useSyncExternalStore(subscribe, () => heldLeave);
  return {
    isAsking: held !== null,
    stay: () => hold(null),
    leave() {
      hold(null);
      // The dialog hands focus back as it closes. Go only after that.
      if (held) setTimeout(held);
    },
  };
}

export function matchRoute(pathname) {
  const path = pathname.replace(/\/+$/, "") || "/";
  if (path === "/") return { name: "drop" };
  if (path === "/person") return { name: "person" };
  if (path === "/progress") return { name: "progress" };
  const document = path.match(/^\/documents\/(\d+)$/);
  if (document) return { name: "document", id: Number(document[1]) };
  return { name: "not-found" };
}

export function Link({ to, onClick, ...props }) {
  function handleClick(event) {
    onClick?.(event);
    const opensElsewhere = event.metaKey || event.ctrlKey || event.shiftKey || event.altKey;
    if (event.defaultPrevented || event.button !== 0 || opensElsewhere) return;
    event.preventDefault();
    navigate(to);
  }
  return <a href={to} onClick={handleClick} {...props} />;
}

/**
 * Give the returned ref to the heading of a view. It takes focus when the view
 * appears or `viewKey` changes, but never pulls focus from a control in use.
 */
export function useViewFocus(viewKey) {
  const ref = useRef(null);
  const previousKey = useRef(null);

  useEffect(() => {
    const isFirst = previousKey.current === null;
    if (viewKey === null || previousKey.current === viewKey) return;
    previousKey.current = viewKey;
    if (isFirst && !hasNavigated) return;
    if (document.activeElement === document.body) {
      ref.current?.focus({ preventScroll: isFirst });
    }
  }, [viewKey]);

  return ref;
}
