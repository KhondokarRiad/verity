export function Logo({ className = "size-7" }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" className={className} aria-hidden>
      <rect x="5" y="2.5" width="19" height="25" rx="3" fill="var(--accent)" />
      <path d="M19 2.5h2a3 3 0 0 1 3 3v2h-5z" fill="var(--accent-hover)" />
      <path d="M9.5 9.5h10M9.5 13.5h7" stroke="white" strokeOpacity=".55" strokeWidth="1.8" strokeLinecap="round" />
      <circle cx="22.5" cy="22.5" r="7" fill="var(--good-ink)" stroke="var(--surface)" strokeWidth="2" />
      <path d="m19.6 22.6 2 2 3.8-4" fill="none" stroke="white" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}
