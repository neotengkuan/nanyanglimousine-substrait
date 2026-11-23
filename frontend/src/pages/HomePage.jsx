import { useState } from "react";
import FleetCard from "../components/FleetCard.jsx";
import BookingForm from "../components/BookingForm.jsx";
import BookingSuccess from "../components/BookingSuccess.jsx";
import { ArrowRightIcon, PlaneIcon, ClockIcon, ChatIcon } from "../components/Icons.jsx";
import { Link } from "../lib/router.jsx";
import { ASSISTANT_URL, EXTERNAL_LINK_PROPS } from "../lib/links.js";

export default function HomePage({ fleet, policy, company, navigate }) {
  const [result, setResult] = useState(null);

  const stats = [
    { value: company?.hours ?? "24 hours", label: "Operating hours" },
    { value: `${fleet.vehicles.length}`, label: "Vehicles" },
    { value: `${fleet.minimum_hours} hrs`, label: "Minimum hourly booking" },
  ];

  return (
    <div>
      {/* Hero */}
      <section className="relative overflow-hidden border-b border-ink-800">
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 opacity-[0.35]"
          style={{
            background:
              "radial-gradient(60% 60% at 78% 0%, rgba(200,151,60,0.22) 0%, transparent 62%), radial-gradient(45% 50% at 12% 100%, rgba(200,151,60,0.09) 0%, transparent 70%)",
          }}
        />
        <div className="relative mx-auto max-w-6xl px-5 pb-14 pt-12 sm:px-8 sm:pt-20">
          {/* The marked-up crest carries the wordmark, so it leads the hero. The intrinsic
              width/height attributes plus object-contain keep it sharp and unstretched at
              every breakpoint (214px cap on phones, 288px from sm). */}
          <img
            src="/nanyang-logo.jpg"
            alt="Nanyang Limousine"
            width={512}
            height={512}
            className="mb-7 h-auto w-[13.5rem] rounded-2xl ring-1 ring-ink-700/70 sm:mb-9 sm:w-72"
            decoding="async"
            fetchPriority="high"
          />
          <p className="eyebrow">Singapore · Chauffeured</p>
          <h1 className="display mt-4 max-w-2xl text-4xl font-semibold leading-[1.06] text-bone-50 sm:text-6xl">
            Arrive exactly as you intend to.
          </h1>
          <p className="mt-5 max-w-xl text-base leading-relaxed text-bone-400 sm:text-lg">
            {company?.summary ??
              "Premium chauffeur and limousine service in Singapore, available 24 hours."}
          </p>

          <div className="mt-8 flex flex-wrap items-center gap-3">
            <a href="#book" className="btn-gold">
              Get an estimate <ArrowRightIcon className="h-4 w-4" />
            </a>
            <button type="button" onClick={() => navigate("/track")} className="btn-ghost">
              Track a booking
            </button>
            <a href={ASSISTANT_URL} {...EXTERNAL_LINK_PROPS} className="btn-ghost">
              <ChatIcon className="h-4 w-4" />
              Talk to our AI assistant
            </a>
          </div>

          <dl className="mt-12 grid max-w-lg grid-cols-3 gap-6 border-t border-ink-800 pt-7">
            {stats.map((s) => (
              <div key={s.label}>
                <dt className="display text-2xl font-semibold text-bone-50">{s.value}</dt>
                <dd className="mt-0.5 text-xs text-bone-500">{s.label}</dd>
              </div>
            ))}
          </dl>
        </div>
      </section>

      {/* Fleet + published rates */}
      <section id="fleet" className="mx-auto max-w-6xl px-5 py-14 sm:px-8">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <p className="eyebrow">The fleet</p>
            <h2 className="display mt-2 text-2xl font-semibold text-bone-50 sm:text-3xl">
              Two vehicles, published rates
            </h2>
          </div>
          <p className="max-w-sm text-sm text-bone-500">
            Every price below is our published rate. Exact quotations still depend on route,
            timing, traffic and stops.
          </p>
        </div>

        <div className="mt-7 grid gap-4 sm:grid-cols-2">
          {fleet.vehicles.map((v) => (
            <FleetCard
              key={v.key}
              vehicle={v}
              capacity={fleet.capacity}
              currency={fleet.currency}
              selected={false}
              onSelect={() => document.getElementById("book")?.scrollIntoView({ behavior: "smooth" })}
            />
          ))}
        </div>

        {/* Waiting rules — verbatim from knowledge.json */}
        {policy?.waiting && (
          <div className="mt-6 grid gap-3 sm:grid-cols-2">
            {[
              ["Arrival booking", policy.waiting.structured.airport_arrival],
              ["Point-to-point", policy.waiting.structured.point_to_point],
            ].map(([label, w]) => (
              <div key={label} className="card flex gap-3 p-4">
                <ClockIcon className="mt-0.5 h-5 w-5 shrink-0 text-gold-500/80" />
                <div>
                  <p className="text-sm font-medium text-bone-100">{label}</p>
                  <p className="mt-0.5 text-xs leading-relaxed text-bone-400">
                    {w.free_minutes} minutes free waiting, then S${w.block_fee_sgd} per{" "}
                    {w.block_minutes}-minute block (maximum {w.max_blocks} blocks). After that the
                    passenger may be treated as a no-show — {w.max_total_minutes} minutes in total.
                  </p>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* Booking */}
      <section id="book" className="scroll-mt-20 border-t border-ink-800 bg-ink-900/40">
        <div className="mx-auto max-w-6xl px-5 py-14 sm:px-8">
          <div className="mb-7 flex flex-wrap items-end justify-between gap-4">
            <div>
              <p className="eyebrow">Book</p>
              <h2 className="display mt-2 text-2xl font-semibold text-bone-50 sm:text-3xl">
                {result ? "You're all set" : "Request your car"}
              </h2>
            </div>
            <p className="max-w-xs text-sm text-bone-500">
              Not sure which service or vehicle you need?{" "}
              <a
                href={ASSISTANT_URL}
                {...EXTERNAL_LINK_PROPS}
                className="inline-flex items-center gap-1 font-medium text-gold-300 underline decoration-gold-500/40 underline-offset-2 hover:text-gold-200"
              >
                <ChatIcon className="h-3.5 w-3.5" />
                Talk to our AI assistant
              </a>
            </p>
          </div>

          {result ? (
            <BookingSuccess result={result} navigate={navigate} company={company} />
          ) : (
            <BookingForm
              fleet={fleet}
              policy={policy}
              navigate={navigate}
              onSuccess={(r) => {
                setResult(r);
                document.getElementById("book")?.scrollIntoView({ behavior: "smooth" });
              }}
            />
          )}
        </div>
      </section>

      {/* Cross-border teaser */}
      <section className="border-t border-ink-800">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center gap-4 px-5 py-8 sm:px-8">
          <PlaneIcon className="h-5 w-5 shrink-0 text-gold-500/80" />
          <p className="flex-1 text-sm text-bone-400">
            Travelling to Malaysia? Cross-border trips are limited to licensed cross-border
            taxis. Read what that means for your booking.
          </p>
          <Link to="/cross-border" navigate={navigate} className="btn-ghost shrink-0 !py-2 !text-xs">
            Cross-border rules
          </Link>
        </div>
      </section>
    </div>
  );
}