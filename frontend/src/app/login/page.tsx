"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useRouter, useSearchParams } from "next/navigation";
import { CheckCircle2 } from "lucide-react";
import { Suspense, useEffect, useState } from "react";
import { Logo } from "@/components/logo";
import { Button, ErrorNote, Spinner } from "@/components/ui";
import { api, API_BASE } from "@/lib/api";
import type { User } from "@/lib/types";

/** "slow" while the API has not answered its health check: a hosted demo on a free plan sleeps when idle
 *  and needs up to a minute to start, so say so instead of letting the first sign-in fail silently. */
function useServerState(): "checking" | "slow" | "ready" {
  const [state, setState] = useState<"checking" | "slow" | "ready">("checking");
  useEffect(() => {
    let cancelled = false;
    let retry: ReturnType<typeof setTimeout> | undefined;
    const slow = setTimeout(() => setState((s) => (s === "checking" ? "slow" : s)), 1500);
    const ping = async () => {
      try {
        const res = await fetch(`${API_BASE}/health`, { cache: "no-store" });
        if (res.ok) {
          if (!cancelled) setState("ready");
          return;
        }
      } catch {
        // not reachable yet
      }
      if (!cancelled) {
        setState("slow");
        retry = setTimeout(ping, 4000);
      }
    };
    void ping();
    return () => {
      cancelled = true;
      clearTimeout(slow);
      clearTimeout(retry);
    };
  }, []);
  return state;
}

const DEMO = [
  { role: "Admin", email: "admin@verity.local", password: "ChangeMe!2024" },
  { role: "Reviewer", email: "reviewer@verity.local", password: "Review!2024" },
  { role: "Viewer", email: "viewer@verity.local", password: "Viewer!2024" },
];

function LoginForm() {
  const router = useRouter();
  const params = useSearchParams();
  const qc = useQueryClient();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<unknown>(null);
  const [busy, setBusy] = useState(false);
  const server = useServerState();

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const res = await api<{ user: User }>("/auth/login", { method: "POST", json: { email, password } });
      qc.setQueryData(["me"], res.user);
      const next = params.get("next");
      router.replace(next && next.startsWith("/") && !next.startsWith("//") ? next : "/");
    } catch (err) {
      setError(err);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="grid min-h-screen lg:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)]">
      <aside className="relative hidden overflow-hidden border-r border-line bg-surface/40 lg:flex lg:flex-col lg:justify-center lg:px-14">
        <div className="mx-auto w-full max-w-lg">
          <Art />
          <h2 className="mt-8 text-[28px] font-semibold leading-tight tracking-tight text-ink">Read every invoice.<br />Check every total.</h2>
          <ul className="mt-5 space-y-2.5 text-sm text-ink-2">
            {["OCR and AI extraction into structured records", "Arithmetic, duplicate and confidence checks", "Every record cross-verified against the other documents"].map((t) => (
              <li key={t} className="flex items-start gap-2">
                <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-accent-ink" aria-hidden />
                {t}
              </li>
            ))}
          </ul>
        </div>
      </aside>
      <div className="flex items-center justify-center px-4 py-10">
      <div className="w-full max-w-sm">
        <div className="mb-8 flex flex-col items-center text-center">
          <Logo className="size-12" />
          <h1 className="mt-4 text-[22px] font-semibold tracking-tight">Sign in to Verity</h1>
          <p className="mt-1 text-sm text-ink-2">Document intelligence for finance teams</p>
        </div>
        {server === "slow" && (
          <div role="status" className="mb-4 flex items-start gap-2.5 rounded-xl border border-line bg-sky-soft px-3.5 py-3 text-sm text-ink-2">
            <Spinner className="mt-0.5 size-4 shrink-0" />
            <span>
              <span className="font-medium text-ink">Starting the server…</span> After a quiet period it can take up to a
              minute to wake up. This message disappears when it is ready.
            </span>
          </div>
        )}
        <form onSubmit={submit} className="space-y-4 rounded-2xl border border-line bg-surface p-6 shadow-card">
          <label className="block">
            <span className="mb-1 block text-sm font-medium">Email</span>
            <input
              type="email"
              autoComplete="username"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="h-10 w-full rounded-lg border border-line-strong/80 bg-surface px-3 text-sm"
            />
          </label>
          <label className="block">
            <span className="mb-1 block text-sm font-medium">Password</span>
            <input
              type="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="h-10 w-full rounded-lg border border-line-strong/80 bg-surface px-3 text-sm"
            />
          </label>
          {error ? <ErrorNote error={error} /> : null}
          <Button type="submit" variant="primary" loading={busy} className="h-10 w-full">
            Sign in
          </Button>
        </form>
        {process.env.NEXT_PUBLIC_SHOW_DEMO_ACCOUNTS !== "false" && (
          <div className="mt-6 rounded-xl border border-dashed border-line-strong p-4 text-xs text-ink-2">
            <div className="mb-2 font-medium text-ink">Demo accounts (local development)</div>
            <ul className="space-y-1.5">
              {DEMO.map((d) => (
                <li key={d.email} className="flex items-center justify-between gap-2">
                  <span>
                    <span className="inline-block w-16 text-ink">{d.role}</span>
                    <span className="font-mono">{d.email}</span>
                  </span>
                  <button
                    type="button"
                    className="text-accent-ink hover:underline"
                    onClick={() => {
                      setEmail(d.email);
                      setPassword(d.password);
                    }}
                  >
                    Use
                  </button>
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
      </div>
    </div>
  );
}

/** An original composition in the brand palette: documents, a checked total and a small report. */
function Art() {
  return (
    <svg viewBox="0 0 480 380" className="h-auto w-full" aria-hidden>
      <path d="M84 62c54-46 162-48 216-10 58 41 126 36 144 104 17 66-32 116-94 138-70 25-118 58-196 36C80 308 26 254 34 182 39 132 48 95 84 62z" fill="var(--sky)" opacity=".8" />
      <path d="M322 30c38-10 86 10 96 48 9 34-20 58-52 60-35 2-74-14-80-46-5-28 8-54 36-62z" fill="var(--peach)" />
      <circle cx="64" cy="296" r="24" fill="var(--peach)" opacity=".85" />
      <circle cx="446" cy="214" r="9" fill="var(--accent)" opacity=".35" />
      <circle cx="120" cy="58" r="6" fill="var(--coral)" opacity=".6" />
      <g transform="rotate(-8 190 196)">
        <rect x="112" y="92" width="150" height="196" rx="14" fill="var(--surface)" stroke="var(--line-strong)" />
        <rect x="132" y="116" width="70" height="10" rx="5" fill="var(--ord-2)" />
        <rect x="132" y="140" width="108" height="7" rx="3.5" fill="var(--line-strong)" />
        <rect x="132" y="156" width="90" height="7" rx="3.5" fill="var(--line-strong)" />
        <rect x="132" y="172" width="100" height="7" rx="3.5" fill="var(--line-strong)" />
      </g>
      <rect x="190" y="112" width="166" height="212" rx="16" fill="var(--surface)" stroke="var(--line-strong)" />
      <path d="M206 112h134a16 16 0 0 1 16 16v28H190v-28a16 16 0 0 1 16-16z" fill="var(--accent)" />
      <rect x="210" y="128" width="66" height="9" rx="4.5" fill="#fff" opacity=".75" />
      {[176, 196, 216, 236].map((y, i) => (
        <g key={y}>
          <rect x="210" y={y} width={[86, 70, 92, 60][i]} height="7" rx="3.5" fill="var(--line-strong)" />
          <rect x="300" y={y} width="30" height="7" rx="3.5" fill="var(--ink-3)" opacity=".45" />
        </g>
      ))}
      <rect x="210" y="258" width="122" height="1.5" fill="var(--line-strong)" />
      <rect x="210" y="270" width="42" height="9" rx="4.5" fill="var(--ink-2)" opacity=".55" />
      <rect x="290" y="270" width="40" height="9" rx="4.5" fill="var(--coral)" />
      <rect x="326" y="250" width="124" height="96" rx="14" fill="var(--surface)" stroke="var(--line)" />
      <rect x="344" y="292" width="15" height="36" rx="3" fill="var(--series-1)" />
      <rect x="366" y="276" width="15" height="52" rx="3" fill="var(--series-2)" />
      <rect x="388" y="300" width="15" height="28" rx="3" fill="var(--series-3)" />
      <rect x="410" y="268" width="15" height="60" rx="3" fill="var(--series-1)" />
      <rect x="340" y="328" width="92" height="1.5" fill="var(--line-strong)" />
      <circle cx="352" cy="112" r="24" fill="var(--coral)" stroke="var(--surface)" strokeWidth="5" />
      <path d="m341 112 8 8 14-15" fill="none" stroke="#fff" strokeWidth="5" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

export default function LoginPage() {
  return (
    <Suspense>
      <LoginForm />
    </Suspense>
  );
}
