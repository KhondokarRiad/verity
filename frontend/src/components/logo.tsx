export function Logo({ className = "size-7" }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" className={className} aria-hidden>
      <rect x="4.5" y="2.5" width="19" height="25" rx="4" fill="var(--accent)" />
      <path d="M17.5 2.5h2a4 4 0 0 1 4 4v2h-6z" fill="var(--accent-hover)" />
      <path d="M9 10h8M9 14h10M9 18h5" stroke="white" strokeOpacity=".6" strokeWidth="1.8" strokeLinecap="round" />
      <circle cx="22.5" cy="22.5" r="7" fill="var(--coral)" stroke="var(--surface)" strokeWidth="2" />
      <path d="m19.6 22.6 2 2 3.8-4" fill="none" stroke="white" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}
