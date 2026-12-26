import { useSyncExternalStore } from "react";

import { listDocuments } from "../api.js";

const listeners = new Set();
let count = null;
let latest = 0;

/** Ask the server again how many wait for a person. Call it after loading or rejecting one. */
export async function refreshWaiting() {
  latest += 1;
  const turn = latest;
  let next;
  try {
    next = (await listDocuments()).documents.length;
  } catch {
    // The count is a courtesy. The page itself says when the server is off.
    next = null;
  }
  if (turn !== latest) return;
  count = next;
  listeners.forEach((listener) => listener());
}

function subscribe(listener) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** How many wait for a person, or null while nobody knows. */
export const useWaitingCount = () => useSyncExternalStore(subscribe, () => count);
