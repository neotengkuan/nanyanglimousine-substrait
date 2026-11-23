import { CheckIcon } from "./Icons.jsx";
import { formatDateTime, money } from "../lib/format.js";
import { serviceLabel } from "../lib/labels.js";

export default function BookingSuccess({ result, navigate, company }) {
  return (
    <div className="card mx-auto max-w-xl overflow-hidden">
      <div className="border-b border-ink-700/70 bg-emerald-500/[0.07] px-6 py-5 text-center">
        <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-full border border-emerald-400/40 bg-emerald-400/15 text-emerald-300">
          <CheckIcon className="h-6 w-6" />
        </div>
        <h2 className="display mt-3 text-2xl font-semibold text-bone-50">Request received</h2>
        <p className="mt-1 text-sm text-bone-400">
          Our reservations team will confirm your booking shortly.
        </p>
      </div>

      <div className="px-6 py-5">
        <p className="text-center text-[11px] font-semibold uppercase tracking-[0.18em] text-bone-500">
          Your booking reference
        </p>
        <p className="display mt-1 text-center text-3xl font-semibold tracking-wide text-gold-300">
          {result.reference}
        </p>

        <dl className="mt-5 space-y-2.5 rounded-xl border border-ink-700/70 bg-ink-950/40 px-4 py-3.5 text-sm">
          <div className="flex justify-between gap-3">
            <dt className="text-bone-500">Service</dt>
            <dd className="text-right text-bone-200">{serviceLabel(result.service_type)}</dd>
          </div>
          <div className="flex justify-between gap-3">
            <dt className="text-bone-500">Vehicle</dt>
            <dd className="text-right text-bone-200">{result.vehicle_name}</dd>
          </div>
          <div className="flex justify-between gap-3">
            <dt className="text-bone-500">Pickup</dt>
            <dd className="text-right text-bone-200">{formatDateTime(result.pickup_at)}</dd>
          </div>
          <div className="flex justify-between gap-3">
            <dt className="text-bone-500">Estimated total</dt>
            <dd className="text-right font-medium text-gold-300">
              {money(result.quoted_total_cents, result.currency)}
            </dd>
          </div>
        </dl>

        {result.cross_border && (
          <div className="mt-3 rounded-xl border border-amber-500/30 bg-amber-500/[0.07] px-4 py-3">
            <p className="text-xs leading-relaxed text-amber-200">
              Cross-border trips are limited to licensed cross-border taxis. Our team will confirm
              vehicle eligibility before your trip.
            </p>
          </div>
        )}

        <div className="mt-5 flex flex-col gap-2 sm:flex-row">
          <button
            type="button"
            onClick={() => navigate(`/track?ref=${encodeURIComponent(result.reference)}`)}
            className="btn-gold flex-1"
          >
            Track this booking
          </button>
          <button type="button" onClick={() => navigate("/")} className="btn-ghost flex-1">
            Book another car
          </button>
        </div>

        <p className="mt-4 text-center text-[11px] leading-relaxed text-bone-500">
          {result.staff_confirmation}
        </p>
        <p className="mt-2 text-center text-xs text-bone-500">
          Keep your reference handy. Questions? Call{" "}
          <a
            href={`tel:${company?.phone?.replace(/\s/g, "")}`}
            className="text-bone-300 underline decoration-ink-600 underline-offset-2"
          >
            {company?.phone}
          </a>
          .
        </p>
      </div>
    </div>
  );
}