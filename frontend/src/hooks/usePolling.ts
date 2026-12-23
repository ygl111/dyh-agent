import { useEffect, useRef } from "react";

export function usePolling(callback: () => void | Promise<void>, intervalMs: number): void {
  const callbackRef = useRef(callback);
  const runningRef = useRef(false);
  callbackRef.current = callback;

  useEffect(() => {
    const timer = window.setInterval(() => {
      if (runningRef.current) return;
      runningRef.current = true;
      Promise.resolve()
        .then(() => callbackRef.current())
        .catch(() => undefined)
        .finally(() => { runningRef.current = false; });
    }, intervalMs);
    return () => window.clearInterval(timer);
  }, [intervalMs]);
}
