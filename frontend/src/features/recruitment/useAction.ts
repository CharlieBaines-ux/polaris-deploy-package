import { useRef, useState } from "react";
import { ApiError } from "../../api/client";

/** Asks for a non-blank reason; returns null if cancelled or blank. */
export const askReason = (question: string): string | null => window.prompt(question)?.trim() || null;

/** Runs a mutation once at a time (synchronous guard), surfaces the server message, then refreshes. */
export function useAction(refresh: () => void) {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const inflight = useRef(false);
  const run = async (fn: () => Promise<unknown>) => {
    if (inflight.current) return;
    inflight.current = true;
    setError(null); setBusy(true);
    try { await fn(); refresh(); }
    catch (e) { setError(e instanceof ApiError ? e.message : "That did not work."); }
    finally { inflight.current = false; setBusy(false); }
  };
  return { error, busy, run };
}
