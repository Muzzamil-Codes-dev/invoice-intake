/** What the "One document" page remembers while someone works on it. */
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { checkDocument } from "../api.js";
import { plural } from "../words.js";
import { announce } from "./announce.js";
import { correctionsFrom, dropTicksOf, keepTicks, reasonKey } from "./documentReview.js";

/** Long enough to finish typing an amount. */
export const PAUSE_MS = 400;

const NO_CORRECTIONS = "{}";

/**
 * Typed values, the latest check and the ticks of a document that waits for a person.
 *
 * `checked.key` says which corrections the reasons belong to. As long as it is not the
 * key of what is typed now, a check is due and nothing can be loaded.
 */
export function useReview(document) {
  const [typed, setTyped] = useState({});
  const [checked, setChecked] = useState({
    key: NO_CORRECTIONS,
    values: document.values,
    reasons: document.reasons,
    duplicate: document.duplicate,
    earlier: document.earlier,
    suggestion: document.suggestion,
  });
  const [ticks, setTicks] = useState(() => new Set());
  const [failure, setFailure] = useState(null);
  const [turn, setTurn] = useState(0);

  const corrections = useMemo(() => correctionsFrom(document.values, typed), [document, typed]);
  const key = JSON.stringify(corrections);
  const isCurrent = key === checked.key;

  /** Take over a newer verdict, from a check or from an attempt to load. */
  const takeVerdict = useCallback((verdict) => {
    setChecked((before) => ({ ...before, ...verdict }));
    setTicks((before) => keepTicks(before, verdict.reasons));
    setFailure(null);
    const count = verdict.reasons.length;
    announce(count ? `Checked. ${plural(count, "problem")} left.` : "Checked. Nothing stops it now.");
  }, []);

  useEffect(() => {
    if (isCurrent) return undefined;
    // Cleaning up gives up on this check, so a late answer can never replace a newer one.
    const controller = new AbortController();
    const pause = setTimeout(async () => {
      try {
        const verdict = await checkDocument(document.id, JSON.parse(key), controller.signal);
        if (!controller.signal.aborted) takeVerdict({ key, ...verdict });
      } catch (error) {
        if (!controller.signal.aborted) setFailure({ key, error });
      }
    }, PAUSE_MS);
    return () => {
      clearTimeout(pause);
      controller.abort();
    };
  }, [document.id, key, isCurrent, turn, takeVerdict]);

  const type = useCallback((field, text) => {
    setTyped((before) => ({ ...before, [field]: text }));
    setTicks((before) => dropTicksOf(before, field));
  }, []);

  const toggleTick = useCallback((reason) => {
    setTicks((before) => {
      const after = new Set(before);
      if (!after.delete(reasonKey(reason))) after.add(reasonKey(reason));
      return after;
    });
  }, []);

  function retryCheck() {
    setFailure(null);
    setTurn((before) => before + 1);
  }

  return {
    typed,
    type,
    corrections,
    checked,
    ticks,
    toggleTick,
    takeVerdict: (verdict) => takeVerdict({ key, ...verdict }),
    checkError: !isCurrent && failure?.key === key ? failure.error : null,
    isChecking: !isCurrent && failure?.key !== key,
    retryCheck,
  };
}

/** Runs one request at a time, so a double click sends once. Keeps the error to show. */
export function useSending() {
  const isRunning = useRef(false);
  const [isSending, setIsSending] = useState(false);
  const [error, setError] = useState(null);

  async function send(request) {
    if (isRunning.current) return;
    isRunning.current = true;
    setIsSending(true);
    setError(null);
    try {
      await request();
    } catch (problem) {
      setError(problem);
    } finally {
      isRunning.current = false;
      setIsSending(false);
    }
  }

  return { send, isSending, error };
}
