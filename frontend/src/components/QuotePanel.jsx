import { money, hoursLabel } from "../lib/format.js";
import { serviceLabel } from "../lib/labels.js";
import { Spinner } from "./ui.jsx";
import { ClockIcon, InfoIcon } from "./Icons.jsx";

export default function QuotePanel({ quote, loading, error, vehicleName, currency }) {
  if (error) {
    return (
      <div className="card p-5">
        <p className="eyebrow">Estimate</p>
        <p className="mt-2 text-sm text-rose-200">{error}</p>
      </div>
    );
  }

  if (!quote) {
    return (
      <div className="card flex min-h-[13rem] flex-col items-center justify-center gap-2 p-5 text-center">
        <ClockIcon className="h-6 w-6 text-ink-600" />
        <p className="text-sm text-bone-500">
          {loading ? "Working out your fare…" : "Choose a service and vehicle to see your estimate."}
        </p>
        {loading && <Spinner className="h-4 w-4 text-gold-400" />}
      </div>
    );
  }

  return (
    <div className="card overflow-hidden">
      <div className="border-b border-ink-700/70 px-5 py-4">
        <div className="flex items-center justify-between">
          <p className="eyebrow">Your estimate</p>
          {loading && <Spinner className="h-3.5 w-3.5 text-gold-400" />}
        </div>
        <p className="display mt-1 text-lg font-semibold text-bone-50">{vehicleName}</p>
        <p className="mt-0.5 text-xs text-bone-500">
          {serviceLabel(quote.service_type)}
          {quote.hours > 0 ? ` · ${hoursLabel(quote.hours)}` : ""}
        </p>
      </div>

      <div className={`px-5 py-4 ${loading ? "opacity-60" : ""} transition-opacity`}>
        <ul className="space-y-2 text-sm">
          {quote.lines.map((line) => (
            <li key={line.label} className="flex items-start justify-between gap-3">
              <span className="text-bone-400">{line.label}</span>
              <span className="shrink-0 tabular-nums text-bone-200">
                {money(line.amount_cents, quote.currency)}
              </span>
            </li>
          ))}
        </ul>

        <div className="mt-4 flex items-baseline justify-between border-t border-ink-700/70 pt-3.5">
          <span className="text-sm font-medium text-bone-200">Estimated total</span>
          <span className="display text-2xl font-semibold tabular-nums text-gold-300">
            {money(quote.total_cents, quote.currency)}
          </span>
        </div>

        {quote.pending_staff.length > 0 && (
          <div className="mt-4 rounded-lg border border-ink-700/70 bg-ink-950/50 px-3.5 py-3">
            <p className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-[0.14em] text-bone-500">
              <InfoIcon className="h-3.5 w-3.5" /> Not included in this estimate
            </p>
            <ul className="mt-1.5 space-y-1 text-xs leading-relaxed text-bone-400">
              {quote.pending_staff.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          </div>
        )}

        {quote.notes.length > 0 && (
          <ul className="mt-3 space-y-1 text-[11px] leading-relaxed text-bone-500">
            {quote.notes.map((n) => (
              <li key={n}>{n}</li>
            ))}
          </ul>
        )}
      </div>

      <p className="border-t border-ink-700/70 bg-ink-950/40 px-5 py-3 text-[11px] leading-relaxed text-bone-500">
        {quote.exact_quote_note}
      </p>
    </div>
  );
}

export { money };