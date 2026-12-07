import { useEffect, useRef } from "react";

/** Calls `fn` every `ms` (after the previous call settles). Restarts when `deps` change. */
export function usePolling(fn, ms, deps = []) {
  const saved = useRef(fn);
  saved.current = fn;
  useEffect(() => {
    let stopped = false;
    let timer;
    const loop = async () => {
      await saved.current();
      if (!stopped) timer = setTimeout(loop, ms);
    };
    loop();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ms, ...deps]);
}
