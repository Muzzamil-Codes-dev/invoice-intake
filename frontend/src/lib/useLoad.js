import { useCallback, useEffect, useRef, useState } from "react";

/**
 * Fetch something when the page opens and whenever `key` changes.
 *
 *   const { data, error, isLoading, reload, setData } = useLoad((signal) => getDocument(id, signal), id);
 *
 * `reload` keeps the old data on screen while the new is on its way.
 */
export function useLoad(load, key = "") {
  const [state, setState] = useState({ key, data: null, error: null, isLoading: true });
  const [turn, setTurn] = useState(0);
  const latest = useRef(load);
  latest.current = load;

  useEffect(() => {
    const controller = new AbortController();
    setState((before) => ({
      key,
      data: before.key === key ? before.data : null,
      error: null,
      isLoading: true,
    }));
    latest.current(controller.signal).then(
      (data) => {
        if (!controller.signal.aborted) setState({ key, data, error: null, isLoading: false });
      },
      (error) => {
        if (controller.signal.aborted) return;
        setState((before) => ({ ...before, error, isLoading: false }));
      },
    );
    return () => controller.abort();
  }, [key, turn]);

  const reload = useCallback(() => setTurn((before) => before + 1), []);
  const setData = useCallback((data) => setState((before) => ({ ...before, data })), []);
  // Never show the old page's data for the moment before the effect runs.
  const current = state.key === key ? state : { data: null, error: null, isLoading: true };
  return { data: current.data, error: current.error, isLoading: current.isLoading, reload, setData };
}
