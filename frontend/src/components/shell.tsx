"use client";

import { useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  ClipboardCheck,
  FileText,
  GitCompareArrows,
  LayoutDashboard,
  LogOut,
  Menu,
  Monitor,
  Moon,
  Search,
  Sun,
  Table2,
  Upload,
  Users,
  X,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import { api } from "@/lib/api";
import { useMe, useMeta, useReviewCount } from "@/lib/hooks";
import { Logo } from "./logo";
import { useTheme } from "./providers";
import { cx, Loading } from "./ui";

const NAV = [
  { href: "/", label: "Dashboard", icon: LayoutDashboard },
  { href: "/upload", label: "Upload", icon: Upload, minRole: "reviewer" },
  { href: "/documents", label: "Documents", icon: FileText },
  { href: "/review", label: "Review queue", icon: ClipboardCheck, badge: true },
  { href: "/records", label: "Records", icon: Table2 },
  { href: "/search", label: "Search", icon: Search },
  { href: "/reconcile", label: "Cross-verify", icon: GitCompareArrows },
  { href: "/jobs", label: "Jobs", icon: Activity },
  { href: "/admin/users", label: "Users", icon: Users, minRole: "admin" },
] as const;

const RANK = { viewer: 0, reviewer: 1, admin: 2 } as const;

function initials(name: string): string {
  const parts = name.replace(/@.*/, "").split(/[\s._-]+/).filter(Boolean);
  return ((parts[0]?.[0] ?? "") + (parts.length > 1 ? parts[parts.length - 1][0] : "")).toUpperCase() || "?";
}

function isActive(pathname: string, href: string) {
  return href === "/" ? pathname === "/" : pathname === href || pathname.startsWith(`${href}/`);
}

function ThemeButton() {
  const { pref, cycle } = useTheme();
  const Icon = pref === "dark" ? Moon : pref === "light" ? Sun : Monitor;
  const label = `Theme: ${pref} (click to change)`;
  return (
    <button onClick={cycle} title={label} aria-label={label} className="rounded-lg p-2 text-ink-2 hover:bg-surface-2 hover:text-ink">
      <Icon className="size-4" />
    </button>
  );
}

function NavList({ onNavigate }: { onNavigate?: () => void }) {
  const pathname = usePathname();
  const { data: me } = useMe();
  const { data: reviewCount } = useReviewCount();
  return (
    <nav className="flex flex-col gap-0.5" aria-label="Main">
      {NAV.filter((n) => !("minRole" in n) || (me && RANK[me.role] >= RANK[n.minRole])).map((n) => {
        const active = isActive(pathname, n.href);
        const Icon = n.icon;
        return (
          <Link
            key={n.href}
            href={n.href}
            onClick={onNavigate}
            aria-current={active ? "page" : undefined}
            className={cx(
              "group flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm transition-colors",
              active ? "bg-accent-soft font-medium text-accent-ink" : "text-ink-2 hover:bg-surface-2 hover:text-ink",
            )}
          >
            <Icon className={cx("size-4", active ? "text-accent-ink" : "text-ink-3 group-hover:text-ink-2")} aria-hidden />
            <span className="flex-1">{n.label}</span>
            {"badge" in n && n.badge && !!reviewCount && (
              <span className="tnum rounded-full bg-coral-soft px-1.5 text-xs font-medium text-coral-ink" title={`${reviewCount} records need review`}>
                {reviewCount}
              </span>
            )}
          </Link>
        );
      })}
    </nav>
  );
}

export function AppShell({ children }: { children: ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const qc = useQueryClient();
  const { data: me, isLoading, error } = useMe();
  const { data: meta } = useMeta();
  const [q, setQ] = useState("");
  const [drawer, setDrawer] = useState(false);

  useEffect(() => setDrawer(false), [pathname]);

  if (isLoading || (!me && !error)) return <Loading label="Loading Verity…" />;
  if (!me) return <Loading label="Redirecting to sign in…" />;

  const signOut = async () => {
    await api("/auth/logout", { method: "POST" }).catch(() => undefined);
    qc.clear();
    router.replace("/login");
  };

  const sidebar = (
    <div className="flex h-full flex-col">
      <Link href="/" className="mb-6 flex items-center gap-2.5 px-2.5 pt-1">
        <Logo className="size-8" />
        <span className="leading-tight">
          <span className="block text-[15px] font-semibold tracking-tight text-ink">Verity</span>
          <span className="block text-[11px] text-ink-2">Document intelligence</span>
        </span>
      </Link>
      <NavList onNavigate={() => setDrawer(false)} />
      {meta && (
        <div className="mt-auto rounded-xl border border-line bg-sky-soft/70 px-3 py-2.5 text-xs text-ink-2">
          <div title={meta.llm.enabled ? `Model: ${meta.llm.model}` : "Layout-aware parser (no AI credentials configured)"}>
            Extraction: <span className="font-medium text-ink">{meta.extraction_mode === "heuristic" ? "layout parser" : `${meta.extraction_mode} AI`}</span>
          </div>
          <div className="mt-0.5">Version {meta.version}</div>
        </div>
      )}
    </div>
  );

  return (
    <div className="flex min-h-screen">
      <a href="#main" className="sr-only focus:not-sr-only focus:fixed focus:left-2 focus:top-2 focus:z-50 focus:rounded focus:bg-surface focus:px-3 focus:py-2">
        Skip to content
      </a>
      <aside className="sticky top-0 hidden h-screen w-60 shrink-0 border-r border-line bg-surface/75 px-3 py-4 backdrop-blur md:block">{sidebar}</aside>
      {drawer && (
        <div className="fixed inset-0 z-40 md:hidden" role="dialog" aria-modal>
          <div className="absolute inset-0 bg-ink/35" onClick={() => setDrawer(false)} />
          <aside className="absolute inset-y-0 left-0 flex w-64 flex-col border-r border-line bg-surface px-3 py-4">
            <button className="absolute right-2 top-3 p-2 text-ink-2" onClick={() => setDrawer(false)} aria-label="Close menu">
              <X className="size-4" />
            </button>
            {sidebar}
          </aside>
        </div>
      )}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-14 items-center gap-3 border-b border-line bg-page/75 px-4 backdrop-blur-md md:px-6">
          <button className="p-1.5 text-ink-2 md:hidden" onClick={() => setDrawer(true)} aria-label="Open menu">
            <Menu className="size-5" />
          </button>
          <form
            role="search"
            className="relative w-full max-w-md"
            onSubmit={(e) => {
              e.preventDefault();
              if (q.trim()) router.push(`/search?q=${encodeURIComponent(q.trim())}`);
            }}
          >
            <Search className="pointer-events-none absolute left-2.5 top-1/2 size-4 -translate-y-1/2 text-ink-3" aria-hidden />
            <input
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="Search: supplier, invoice no., “over 5000 EUR last month”…"
              aria-label="Search documents and records"
              className="h-9 w-full rounded-lg border border-line bg-surface pl-8 pr-3 text-sm text-ink shadow-sm placeholder:text-ink-3"
            />
          </form>
          <div className="ml-auto flex items-center gap-1">
            <ThemeButton />
            <div className="ml-1 hidden items-center gap-2 sm:flex">
              <div className="text-right">
                <div className="text-xs font-medium leading-tight text-ink">{me.full_name || me.email}</div>
                <div className="text-[11px] capitalize leading-tight text-ink-2">{me.role}</div>
              </div>
              <span className="inline-flex size-8 items-center justify-center rounded-full bg-coral-soft text-xs font-semibold text-coral-ink" aria-hidden>
                {initials(me.full_name || me.email)}
              </span>
            </div>
            <button onClick={signOut} className="ml-1 rounded-lg p-2 text-ink-2 hover:bg-surface-2 hover:text-ink" title="Sign out" aria-label="Sign out">
              <LogOut className="size-4" />
            </button>
          </div>
        </header>
        <main id="main" className="mx-auto w-full max-w-[1400px] flex-1 px-4 py-6 md:px-6">
          {children}
        </main>
      </div>
    </div>
  );
}
