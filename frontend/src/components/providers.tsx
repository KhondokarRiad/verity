"use client";

import { QueryCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { ApiError } from "@/lib/api";
import { ToastProvider } from "./toast";

type ThemePref = "light" | "dark" | "system";
const ThemeCtx = createContext<{ pref: ThemePref; resolved: "light" | "dark"; cycle: () => void }>({
  pref: "system",
  resolved: "light",
  cycle: () => {},
});

export const THEME_SCRIPT = `(function(){try{var p=localStorage.getItem('verity-theme')||'system';var d=p==='dark'||(p==='system'&&window.matchMedia('(prefers-color-scheme: dark)').matches);document.documentElement.setAttribute('data-theme',d?'dark':'light');}catch(e){}})();`;

function ThemeProvider({ children }: { children: ReactNode }) {
  const [pref, setPref] = useState<ThemePref>("system");
  const [resolved, setResolved] = useState<"light" | "dark">("light");

  useEffect(() => {
    const saved = (localStorage.getItem("verity-theme") as ThemePref | null) ?? "system";
    setPref(saved);
  }, []);

  useEffect(() => {
    const mq = window.matchMedia("(prefers-color-scheme: dark)");
    const apply = () => {
      const r = pref === "dark" || (pref === "system" && mq.matches) ? "dark" : "light";
      document.documentElement.setAttribute("data-theme", r);
      setResolved(r);
    };
    apply();
    mq.addEventListener("change", apply);
    return () => mq.removeEventListener("change", apply);
  }, [pref]);

  const cycle = useCallback(() => {
    setPref((p) => {
      const next: ThemePref = p === "system" ? "light" : p === "light" ? "dark" : "system";
      localStorage.setItem("verity-theme", next);
      return next;
    });
  }, []);

  return <ThemeCtx.Provider value={{ pref, resolved, cycle }}>{children}</ThemeCtx.Provider>;
}

export const useTheme = () => useContext(ThemeCtx);

export function Providers({ children }: { children: ReactNode }) {
  const [client] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            refetchOnWindowFocus: false,
            staleTime: 5_000,
            retry: (count, err) => !(err instanceof ApiError && err.status >= 400 && err.status < 500) && count < 2,
          },
        },
        queryCache: new QueryCache({
          onError: (err) => {
            if (err instanceof ApiError && err.status === 401 && !window.location.pathname.startsWith("/login")) {
              const next = encodeURIComponent(window.location.pathname + window.location.search);
              window.location.href = `/login?next=${next}`;
            }
          },
        }),
      }),
  );
  return (
    <QueryClientProvider client={client}>
      <ThemeProvider>
        <ToastProvider>{children}</ToastProvider>
      </ThemeProvider>
    </QueryClientProvider>
  );
}
