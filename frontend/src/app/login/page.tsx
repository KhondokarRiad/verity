"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useState } from "react";
import { Logo } from "@/components/logo";
import { Button, ErrorNote } from "@/components/ui";
import { api } from "@/lib/api";
import type { User } from "@/lib/types";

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
    <div className="flex min-h-screen items-center justify-center px-4">
      <div className="w-full max-w-sm">
        <div className="mb-8 flex flex-col items-center text-center">
          <Logo className="size-11" />
          <h1 className="mt-4 text-xl font-semibold tracking-tight">Sign in to Verity</h1>
          <p className="mt-1 text-sm text-ink-2">Document intelligence for finance teams</p>
        </div>
        <form onSubmit={submit} className="space-y-4 rounded-xl border border-line bg-surface p-6 shadow-sm">
          <label className="block">
            <span className="mb-1 block text-sm font-medium">Email</span>
            <input
              type="email"
              autoComplete="username"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="h-10 w-full rounded-md border border-line-strong/70 bg-surface px-3 text-sm"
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
              className="h-10 w-full rounded-md border border-line-strong/70 bg-surface px-3 text-sm"
            />
          </label>
          {error ? <ErrorNote error={error} /> : null}
          <Button type="submit" variant="primary" loading={busy} className="h-10 w-full">
            Sign in
          </Button>
        </form>
        {process.env.NEXT_PUBLIC_SHOW_DEMO_ACCOUNTS !== "false" && (
          <div className="mt-6 rounded-lg border border-dashed border-line-strong/70 p-4 text-xs text-ink-2">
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
  );
}

export default function LoginPage() {
  return (
    <Suspense>
      <LoginForm />
    </Suspense>
  );
}
