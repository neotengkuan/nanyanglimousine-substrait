import { statusMeta } from "../lib/format.js";

export function StatusPill({ status, size = "sm" }) {
  const meta = statusMeta(status);
  return (
    <span className={`pill ${meta.className} ${size === "lg" ? "px-3 py-1.5 text-xs" : ""}`}>
      <span className="h-1.5 w-1.5 rounded-full" style={{ backgroundColor: meta.dot }} />
      {meta.label}
    </span>
  );
}

export function Spinner({ className = "h-4 w-4" }) {
  return (
    <svg className={`animate-spin ${className}`} viewBox="0 0 24 24" aria-hidden="true">
      <circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" strokeOpacity="0.25" strokeWidth="2.5" />
      <path d="M21 12a9 9 0 0 0-9-9" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" />
    </svg>
  );
}

export function Notice({ kind = "error", children }) {
  if (!children) return null;
  const tone =
    kind === "error"
      ? "border-rose-500/35 bg-rose-500/10 text-rose-200"
      : kind === "success"
      ? "border-emerald-500/35 bg-emerald-500/10 text-emerald-200"
      : "border-gold-500/30 bg-gold-500/10 text-gold-300";
  return (
    <div role={kind === "error" ? "alert" : "status"} className={`rounded-xl border px-3.5 py-2.5 text-sm ${tone}`}>
      {children}
    </div>
  );
}

export function StatTile({ label, value, hint, accent }) {
  return (
    <div className="card px-5 py-4">
      <p className="text-[11px] font-semibold uppercase tracking-[0.16em] text-bone-500">{label}</p>
      <p className={`display mt-2 text-2xl font-semibold leading-none sm:text-3xl ${accent || "text-bone-50"}`}>{value}</p>
      {hint && <p className="mt-1.5 text-xs text-bone-500">{hint}</p>}
    </div>
  );
}

export function EmptyState({ title, children, icon }) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 px-6 py-14 text-center">
      {icon && <div className="mb-1 text-ink-600">{icon}</div>}
      <p className="text-sm font-medium text-bone-200">{title}</p>
      {children && <p className="max-w-sm text-sm text-bone-500">{children}</p>}
    </div>
  );
}