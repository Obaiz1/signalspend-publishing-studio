"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { api, errorText } from "./api";

/** GET a resource; optionally poll while the tab is visible. `path = null` skips the request. */
export function useApi<T>(path: string | null, opts: { poll?: number | ((d: T | null) => number | false) } = {}) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [status, setStatus] = useState(0);
  const [loading, setLoading] = useState(!!path);
  const pollRef = useRef(opts.poll);
  useEffect(() => {
    pollRef.current = opts.poll;
  });
  const dataRef = useRef<T | null>(null);
  // Set by the effect below: schedules the next poll if the latest data asks for one and none is pending.
  const armRef = useRef<(() => void) | null>(null);

  const reload = useCallback(async () => {
    if (!path) return null;
    try {
      const d = await api<T>(path);
      dataRef.current = d;
      setData(d);
      setError("");
      setStatus(200);
      return d;
    } catch (e) {
      setError(errorText(e));
      setStatus((e as { status?: number }).status || 0);
      return null;
    } finally {
      setLoading(false);
      // Any reload (including one triggered by the page after an upload) can restart polling that had stopped.
      armRef.current?.();
    }
  }, [path]);

  useEffect(() => {
    if (!path) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;
    const arm = () => {
      if (stopped || timer) return;
      const p = pollRef.current;
      const delay = typeof p === "function" ? p(dataRef.current) : p;
      if (!delay) return;
      timer = setTimeout(() => {
        timer = undefined;
        if (document.visibilityState === "visible") void reload();
        else arm();
      }, delay);
    };
    armRef.current = arm;
    const first = async () => {
      await reload(); // state is only set after the request resolves; reload() then arms the next poll
    };
    void first();
    const onVis = () => {
      if (document.visibilityState === "visible") void reload();
    };
    document.addEventListener("visibilitychange", onVis);
    return () => {
      stopped = true;
      armRef.current = null;
      if (timer) clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVis);
    };
  }, [path, reload]);

  return { data, error, status, loading, reload, setData };
}

export function useNow(intervalMs = 30_000): Date {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const t = setInterval(() => setNow(new Date()), intervalMs);
    return () => clearInterval(t);
  }, [intervalMs]);
  return now;
}
