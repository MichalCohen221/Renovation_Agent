import { useCallback, useEffect, useRef, useState } from "react";

const DELAY_MS = 300;

/** Saves the latest scheduled value shortly after it changes, one save at a time.
 *  A value that could not be saved is kept, and `flush` tries it again. */
export function useAutosave<T>(save: (value: T) => Promise<unknown>) {
  const [error, setError] = useState<string | null>(null);
  const timer = useRef<number | undefined>(undefined);
  const pending = useRef<{ value: T } | null>(null);
  const chain = useRef<Promise<boolean>>(Promise.resolve(true));

  /** Save now. Resolves to true when everything is saved. */
  const flush = useCallback((): Promise<boolean> => {
    window.clearTimeout(timer.current);
    chain.current = chain.current.then(async () => {
      const job = pending.current;
      if (!job) return true;
      pending.current = null;
      try {
        await save(job.value);
        setError(null);
        return true;
      } catch (e) {
        pending.current ??= job;
        setError(e instanceof Error ? e.message : "השמירה לא הצליחה.");
        return false;
      }
    });
    return chain.current;
  }, [save]);

  const schedule = useCallback((value: T) => {
    pending.current = { value };
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(flush, DELAY_MS);
  }, [flush]);

  // leaving the screen must not lose the last change
  useEffect(() => () => { void flush(); }, [flush]);

  return { schedule, flush, error };
}
