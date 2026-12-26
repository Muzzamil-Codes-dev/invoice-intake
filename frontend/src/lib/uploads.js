/**
 * The files sent since the page was opened. It lives outside React, so sending
 * goes on while someone looks at another page, and the results are there on return.
 */
import { useSyncExternalStore } from "react";

import { getDocument, listDocuments, sendFile } from "../api.js";
import { OUTCOME_ORDER, outcomeLabel, plural } from "../words.js";
import { announce } from "./announce.js";
import { refreshWaiting } from "./waiting.js";

export const MAX_BYTES = 5 * 1024 * 1024;

const listeners = new Set();
let entries = [];
let nextKey = 1;
let isWorking = false;
let session = 0;
let runKeys = [];

function change(next) {
  entries = next;
  listeners.forEach((listener) => listener());
}

const update = (key, patch) =>
  change(entries.map((entry) => (entry.key === key ? { ...entry, ...patch } : entry)));

/**
 * One entry for each file: `{key, name, carrier, status, message, mayRetry, documents}`.
 * `status` is "waiting", "sending", "done" or "failed".
 */
export const useUploads = () =>
  useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => entries,
  );

async function openFile(file) {
  try {
    return await file.arrayBuffer();
  } catch {
    const problem = new Error("Your browser could not open this file. Choose it again.");
    problem.mayRetry = false;
    throw problem;
  }
}

/** "2 loaded, 1 needs a person", or an empty string when there is nothing yet. */
export function describeOutcomes(documents) {
  return OUTCOME_ORDER.map((outcome) => ({
    outcome,
    count: documents.filter((document) => document.outcome === outcome).length,
  }))
    .filter(({ count }) => count > 0)
    .map(({ outcome, count }) => {
      if (outcome === "needs_person" && count > 1) return `${count} need a person`;
      return `${count} ${outcomeLabel(outcome).toLowerCase()}`;
    })
    .join(", ");
}

async function sendOne(entry) {
  update(entry.key, { status: "sending", message: null });
  const startedIn = session;
  let patch;
  try {
    const bytes = await openFile(entry.file);
    const { documents } = await sendFile({ carrierId: entry.carrier.id, name: entry.name, bytes });
    patch = { status: "done", documents };
  } catch (error) {
    patch = { status: "failed", message: error.message, mayRetry: error.mayRetry ?? true };
  }
  if (startedIn === session) update(entry.key, patch);
}

async function work() {
  if (isWorking) return;
  isWorking = true;
  const startedIn = session;
  let next = entries.find((entry) => entry.status === "waiting");
  while (next) {
    runKeys.push(next.key);
    await sendOne(next);
    if (startedIn !== session) return;
    const sent = entries.find((entry) => entry.key === runKeys.at(-1));
    next = entries.find((entry) => entry.status === "waiting");
    if (next && sent) announce(`${sent.name}: ${describeOutcomes(sent.documents) || sent.message}`);
  }
  isWorking = false;
  announceRun();
  refreshWaiting();
}

function announceRun() {
  const run = entries.filter((entry) => runKeys.includes(entry.key));
  runKeys = [];
  const failed = run.filter((entry) => entry.status === "failed").length;
  const outcomes = describeOutcomes(run.flatMap((entry) => entry.documents));
  const parts = [`Finished ${plural(run.length, "file")}`];
  if (outcomes) parts.push(outcomes);
  if (failed) parts.push(`${plural(failed, "file")} could not be sent`);
  announce(`${parts.join(". ")}.`);
}

/** Put files in the queue. They are sent one at a time, in the order they came. */
export function addFiles(files, carrier) {
  const added = files.map((file) => {
    const isTooBig = file.size > MAX_BYTES;
    return {
      key: nextKey++,
      file,
      name: file.name,
      carrier: { id: carrier.id, name: carrier.name },
      status: isTooBig ? "failed" : "waiting",
      message: isTooBig ? "This file is over 5 MB, so it was not sent. Ask the carrier to split it." : null,
      mayRetry: false,
      documents: [],
    };
  });
  change([...entries, ...added]);
  const tooBig = added.filter((entry) => entry.status === "failed").length;
  if (tooBig) announce(`${plural(tooBig, "file")} over 5 MB ${tooBig === 1 ? "was" : "were"} not sent.`);
  if (tooBig < added.length) work();
}

/** Send every file again that failed for a reason that may have passed. */
export function retryFailed() {
  change(
    entries.map((entry) =>
      entry.status === "failed" && entry.mayRetry ? { ...entry, status: "waiting" } : entry,
    ),
  );
  work();
}

export const forgetFailed = () => change(entries.filter((entry) => entry.status !== "failed"));

/**
 * Someone may have decided a document on its own page since. Move those to where
 * they belong now. `isHandled` marks one that was read again as other documents.
 */
export async function refreshOutcomes() {
  const startedIn = session;
  const open = entries
    .flatMap((entry) => entry.documents)
    .filter((document) => document.outcome === "needs_person" && !document.isHandled);
  if (!open.length) return;
  try {
    const waiting = new Set((await listDocuments()).documents.map(({ id }) => id));
    const gone = open.filter(({ id }) => !waiting.has(id));
    const now = new Map();
    for (const { id } of gone) {
      const { outcome } = await getDocument(id);
      now.set(id, outcome === "needs_person" ? { isHandled: true } : { outcome, reasons: [] });
    }
    if (startedIn !== session || !now.size) return;
    change(
      entries.map((entry) => ({
        ...entry,
        documents: entry.documents.map((document) => ({ ...document, ...now.get(document.id) })),
      })),
    );
  } catch {
    // The results stay as they were. Opening one shows how it is now.
  }
}

/** Start with nothing, for tests. */
export function resetUploads() {
  session += 1;
  isWorking = false;
  runKeys = [];
  change([]);
}
