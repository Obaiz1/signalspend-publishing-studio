"use client";

import { usePathname, useRouter } from "next/navigation";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { api, ApiError, setCsrf } from "./api";
import type { Meta, User } from "./types";

interface SessionState {
  user: User | null;
  meta: Meta | null;
  loading: boolean;
  error: string;
  refresh: () => Promise<User | null>;
  signOut: () => Promise<void>;
  setUser: (u: User) => void;
}

const Ctx = createContext<SessionState | null>(null);

export function SessionProvider({ children }: { children: ReactNode }) {
  const [user, setUserState] = useState<User | null>(null);
  const [meta, setMeta] = useState<Meta | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const refresh = useCallback(async () => {
    try {
      const [m, me] = await Promise.all([
        api<Meta>("/meta"),
        api<{ user: User; csrf_token: string }>("/auth/me").catch((e) => {
          if (e instanceof ApiError && e.status === 401) return null;
          throw e;
        }),
      ]);
      setError("");
      setMeta(m);
      if (me) {
        setCsrf(me.csrf_token);
        setUserState(me.user);
        return me.user;
      }
      setCsrf(null);
      setUserState(null);
      return null;
    } catch (e) {
      setError(e instanceof Error ? e.message : "Can't reach the API.");
      return null;
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    // Initial session fetch from an external system; all state updates happen after the network await.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    void refresh();
  }, [refresh]);

  const signOut = useCallback(async () => {
    try {
      await api("/auth/logout", { method: "POST" });
    } finally {
      setCsrf(null);
      setUserState(null);
    }
  }, []);

  const value = useMemo(
    () => ({ user, meta, loading, error, refresh, signOut, setUser: setUserState }),
    [user, meta, loading, error, refresh, signOut],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useSession(): SessionState {
  const v = useContext(Ctx);
  if (!v) throw new Error("useSession outside SessionProvider");
  return v;
}

/** Redirects to /login when there is no session (after the first check finishes). */
export function useRequireUser(): User | null {
  const { user, loading, error } = useSession();
  const router = useRouter();
  const pathname = usePathname();
  useEffect(() => {
    if (!loading && !user && !error) router.replace(`/login?next=${encodeURIComponent(pathname || "/dashboard")}`);
  }, [loading, user, error, router, pathname]);
  return user;
}

export function useTimezone(): string {
  const { user, meta } = useSession();
  return user?.timezone || meta?.default_timezone || "UTC";
}
