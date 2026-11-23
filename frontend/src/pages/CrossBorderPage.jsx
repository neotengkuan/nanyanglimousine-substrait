import { ShieldIcon, ExternalIcon, InfoIcon } from "../components/Icons.jsx";
import { Notice, Spinner } from "../components/ui.jsx";
import { formatDate } from "../lib/format.js";

// Everything on this page comes from transport-enforcement.json via /api/cross-border.
// Nothing is paraphrased into a claim the file doesn't make: totals, dates, quotas,
// licence names and locations are rendered as stored, and each figure keeps its source
// reference. The page is deliberately explicit that it is background, not live advice.

function Stat({ label, value, note }) {
  return (
    <div className="rounded-xl border border-ink-700/70 bg-ink-950/40 px-4 py-3">
      <p className="text-[11px] font-semibold uppercase tracking-[0.14em] text-bone-500">{label}</p>
      <p className="display mt-1 text-2xl font-semibold text-bone-50">{value}</p>
      {note && <p className="mt-1 text-[11px] leading-relaxed text-bone-500">{note}</p>}
    </div>
  );
}

function Bullets({ items, ordered = false }) {
  const Tag = ordered ? "ol" : "ul";
  return (
    <Tag className={`mt-2 space-y-1.5 text-sm leading-relaxed text-bone-300 ${ordered ? "list-decimal pl-5" : ""}`}>
      {items.map((item) => (
        <li key={item} className={ordered ? "" : "flex gap-2"}>
          {!ordered && <span className="mt-2 h-1 w-1 shrink-0 rounded-full bg-gold-500/70" />}
          <span>{item}</span>
        </li>
      ))}
    </Tag>
  );
}

export default function CrossBorderPage({ data, loading, error }) {
  if (loading) {
    return (
      <div className="flex justify-center py-28">
        <Spinner className="h-7 w-7 text-gold-400" />
      </div>
    );
  }
  if (error || !data) {
    return (
      <div className="mx-auto max-w-2xl px-5 py-20">
        <Notice kind="error">{error || "This page is unavailable right now."}</Notice>
      </div>
    );
  }

  const sourceByKey = Object.fromEntries(data.sources.map((s) => [s.key, s]));

  return (
    <div className="mx-auto max-w-3xl px-5 py-14 sm:px-8">
      <p className="eyebrow">Cross-border travel</p>
      <h1 className="display mt-2 text-3xl font-semibold text-bone-50 sm:text-4xl">
        What a cheaper cross-border price can and cannot tell you
      </h1>

      <div className="mt-4 flex flex-wrap items-center gap-x-3 gap-y-1.5 text-xs text-bone-500">
        <span className="rounded-full border border-ink-700 bg-ink-900/60 px-2.5 py-1 font-medium text-bone-400">
          Information as of {data.information_as_of}
        </span>
        <span>Last verified {formatDate(data.last_verified)}</span>
      </div>

      <div className="mt-6">
        <Notice kind="warn">
          <span className="flex items-start gap-2">
            <InfoIcon className="mt-0.5 h-4 w-4 shrink-0" />
            <span className="text-xs leading-relaxed">{data.file_role}</span>
          </span>
        </Notice>
      </div>

      {/* The scheme */}
      <section className="mt-8">
        <h2 className="display text-xl font-semibold text-bone-50">The scheme in one paragraph</h2>
        <p className="mt-2 text-sm leading-relaxed text-bone-300">{data.scheme_statement}</p>
      </section>

      {/* Guardrails — first, so a reader cannot mistake the figures for an accusation */}
      <section className="mt-8">
        <h2 className="display text-xl font-semibold text-bone-50">What these figures do not prove</h2>
        <div className="mt-3 rounded-xl border border-emerald-500/25 bg-emerald-500/[0.05] px-4 py-3.5">
          <p className="text-sm leading-relaxed text-bone-200">{data.guardrails.passenger_message}</p>
        </div>
        <Bullets
          items={[
            "A cheaper price is not, on its own, evidence that a service is illegal.",
            "A foreign-registered vehicle being present is not, by itself, evidence of anything illegal.",
            data.guardrails.note_on_5000_checks,
          ]}
        />
      </section>

      {/* Quota */}
      <section className="mt-8">
        <h2 className="display text-xl font-semibold text-bone-50">Licensed cross-border taxi quota</h2>
        <p className="mt-2 text-sm leading-relaxed text-bone-300">{data.quota_statement}</p>
        <div className="mt-3 grid gap-3 sm:grid-cols-3">
          <Stat label="Before 4 May 2026" value={`${data.quota.before_2026_05_04_per_country} / country`} />
          <Stat label="Added 4 May 2026" value={`+${data.quota.additional_per_country} / country`} />
          <Stat
            label="Now"
            value={`${data.quota.current_per_country} / country`}
            note={`${data.quota.current_combined} combined`}
          />
        </div>
        <p className="mt-2 text-xs leading-relaxed text-bone-500">
          Stated target: {data.quota.target_per_country} per country ({data.quota.target_combined}{" "}
          combined). {data.quota.note}
        </p>
      </section>

      {/* Areas */}
      <section className="mt-8">
        <h2 className="display text-xl font-semibold text-bone-50">Where a licensed taxi may go</h2>
        <p className="mt-2 text-sm leading-relaxed text-bone-300">{data.area_statement}</p>

        <div className="mt-4 grid gap-4 sm:grid-cols-2">
          <div className="card p-4">
            <p className="text-sm font-medium text-bone-100">Singapore taxi → Malaysia</p>
            <p className="mt-1 text-[11px] uppercase tracking-wide text-bone-500">Drop-off areas</p>
            <Bullets items={data.areas.singapore_taxi_malaysia_dropoff} />
            <p className="mt-3 text-[11px] uppercase tracking-wide text-bone-500">Ride-hail pick-up points</p>
            <Bullets items={data.areas.singapore_taxi_pickup_points_in_malaysia} />
          </div>
          <div className="card p-4">
            <p className="text-sm font-medium text-bone-100">Malaysian taxi → Singapore</p>
            <p className="mt-1 text-[11px] uppercase tracking-wide text-bone-500">Drop-off</p>
            <p className="mt-1 text-sm text-bone-300">{data.areas.malaysia_taxi_singapore_dropoff}</p>
            <p className="mt-3 text-[11px] uppercase tracking-wide text-bone-500">Ride-hail pick-up points</p>
            <Bullets items={data.areas.malaysia_taxi_pickup_points_in_singapore} />
          </div>
        </div>
        <p className="mt-3 rounded-lg border border-ink-700/70 bg-ink-950/50 px-3.5 py-2.5 text-xs leading-relaxed text-bone-400">
          {data.areas.scope_note}
        </p>
      </section>

      {/* Vehicle eligibility */}
      <section className="mt-8">
        <h2 className="display text-xl font-semibold text-bone-50">Which vehicles may operate</h2>
        <div className="mt-3 flex items-start gap-3 rounded-xl border border-gold-500/30 bg-gold-500/[0.06] px-4 py-3.5">
          <ShieldIcon className="mt-0.5 h-5 w-5 shrink-0 text-gold-400" />
          <p className="text-sm leading-relaxed text-bone-200">{data.eligibility.limousine_rule}</p>
        </div>
        <p className="mt-3 text-sm leading-relaxed text-bone-300">{data.premium_statement}</p>
        <div className="mt-3 grid gap-3 sm:grid-cols-2">
          <div className="rounded-xl border border-ink-700/70 bg-ink-950/40 px-4 py-3">
            <p className="text-[11px] font-semibold uppercase tracking-[0.14em] text-bone-500">Allowed</p>
            <p className="mt-1 text-sm text-bone-200">{data.eligibility.allowed}</p>
          </div>
          <div className="rounded-xl border border-ink-700/70 bg-ink-950/40 px-4 py-3">
            <p className="text-[11px] font-semibold uppercase tracking-[0.14em] text-bone-500">
              2026 vehicle categories
            </p>
            <p className="mt-1 text-sm text-bone-200">{data.eligibility.categories_2026.join(" · ")}</p>
          </div>
        </div>
      </section>

      {/* Enforcement chronology */}
      <section className="mt-8">
        <h2 className="display text-xl font-semibold text-bone-50">Published enforcement updates</h2>
        <ol className="mt-3 space-y-3">
          {data.history.map((h) => (
            <li key={h.date} className="card p-4">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <p className="text-sm font-medium text-bone-100">{formatDate(h.date)}</p>
                <p className="text-[11px] text-bone-500">{h.type}</p>
              </div>
              <p className="mt-1 text-xs text-bone-500">
                {h.scope}
                {h.period_start ? ` · reporting period from ${h.period_start}` : ""}
              </p>
              <div className="mt-2.5 flex flex-wrap gap-x-5 gap-y-1.5 text-sm text-bone-300">
                {h.vehicles_caught != null && (
                  <span>
                    <span className="text-bone-500">Caught: </span>
                    {h.vehicles_caught}
                  </span>
                )}
                {h.vehicles_impounded != null && (
                  <span>
                    <span className="text-bone-500">Impounded: </span>
                    {h.vehicles_impounded}
                  </span>
                )}
                {h.vehicles_impounded_cumulative != null && (
                  <span>
                    <span className="text-bone-500">Cumulative impounded: </span>
                    {h.vehicles_impounded_cumulative}
                  </span>
                )}
                {h.vehicles_checked_cumulative != null && (
                  <span>
                    <span className="text-bone-500">Cumulative checked: </span>
                    {h.vehicles_checked_cumulative}
                  </span>
                )}
                {h.drivers_caught_latest_operation != null && (
                  <span>
                    <span className="text-bone-500">Drivers (latest operation): </span>
                    {h.drivers_caught_latest_operation}
                  </span>
                )}
              </div>
              {h.verification_note && (
                <p className="mt-2 text-[11px] leading-relaxed text-amber-300/90">{h.verification_note}</p>
              )}
              <p className="mt-2 text-[11px] text-bone-500">
                Source:{" "}
                {h.source_refs.map((ref, i) => {
                  const s = sourceByKey[ref];
                  if (!s) return <span key={ref}>{ref}</span>;
                  return (
                    <span key={ref}>
                      {i > 0 ? ", " : ""}
                      <a
                        href={s.url}
                        target="_blank"
                        rel="noreferrer noopener"
                        className="text-bone-400 underline decoration-ink-600 underline-offset-2 hover:text-bone-200"
                      >
                        {s.publisher}, {formatDate(s.date)}
                      </a>
                    </span>
                  );
                })}
              </p>
            </li>
          ))}
        </ol>
      </section>

      {/* Sources */}
      <section className="mt-10 border-t border-ink-800 pt-8">
        <h2 className="display text-xl font-semibold text-bone-50">Official sources</h2>
        <p className="mt-1 text-xs text-bone-500">
          Each link opens the published release on the publisher's own site.
        </p>
        <ul className="mt-4 space-y-2">
          {data.sources.map((s) => (
            <li key={s.key}>
              <a
                href={s.url}
                target="_blank"
                rel="noreferrer noopener"
                className="group flex items-start gap-2 rounded-lg px-2 py-1.5 transition hover:bg-ink-900/60"
              >
                <ExternalIcon className="mt-0.5 h-3.5 w-3.5 shrink-0 text-bone-500 group-hover:text-gold-400" />
                <span>
                  <span className="block text-sm text-bone-200 group-hover:text-bone-50">{s.title}</span>
                  <span className="block text-[11px] text-bone-500">
                    {s.publisher} · {formatDate(s.date)}
                  </span>
                </span>
              </a>
            </li>
          ))}
        </ul>
      </section>

      <p className="mt-8 rounded-xl border border-ink-700/70 bg-ink-950/50 px-4 py-3 text-xs leading-relaxed text-bone-500">
        This page summarises published regulatory material for background. It is not legal
        advice, and rules change — for a current trip, ask our team and check the LTA and MOT
        pages linked above.
      </p>
    </div>
  );
}