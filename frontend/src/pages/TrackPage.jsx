import { useEffect, useState } from "react";
import { api } from "../lib/api.js";
import { formatDateTime, money, hoursLabel, PROGRESS_RAMP } from "../lib/format.js";
import { serviceLabel } from "../lib/labels.js";
import { StatusPill, Notice, Spinner, EmptyState } from "../components/ui.jsx";
import { SearchIcon, PinIcon, PlaneIcon, UsersIcon, BagIcon, ClockIcon } from "../components/Icons.jsx";

const STEPS = [
  { key: "pending", label: "Request received" },
  { key: "confirmed", label: "Confirmed" },
  { key: "in_progress", label: "Chauffeur en route" },
  { key: "completed", label: "Trip completed" },
];

function Progress({ status }) {
  if (status === "cancelled") {
    return (
      <div className="rounded-xl border border-rose-500/30 bg-rose-500/[0.07] px-4 py-3 text-sm text-rose-200">
        This booking was cancelled. Call us if you think that&apos;s a mistake.
      </div>
    );
  }
  const activeIndex = Math.max(0, STEPS.findIndex((s) => s.key === status));

  return (
    <ol className="grid gap-3 sm:grid-cols-4">
      {STEPS.map((step, i) => {
        const done = i <= activeIndex;
        const current = i === activeIndex;
        return (
          <li key={step.key}>
            <div
              className="h-1 rounded-full"
              style={{ backgroundColor: done ? PROGRESS_RAMP[1] : "#22222b" }}
            />
            <p className={`mt-2 flex items-center gap-1.5 text-xs font-medium ${done ? "text-bone-100" : "text-bone-500"}`}>
              {current && (
                <span
                  className="h-1.5 w-1.5 shrink-0 rounded-full"
                  style={{ backgroundColor: PROGRESS_RAMP[0] }}
                />
              )}
              {step.label}
            </p>
          </li>
        );
      })}
    </ol>
  );
}

function Detail({ icon, label, children }) {
  return (
    <div className="flex items-start gap-3">
      <span className="mt-0.5 text-bone-500">{icon}</span>
      <div>
        <dt className="text-[11px] font-semibold uppercase tracking-[0.14em] text-bone-500">{label}</dt>
        <dd className="mt-0.5 text-sm text-bone-100">{children}</dd>
      </div>
    </div>
  );
}

export default function TrackPage({ initialRef, company, policy }) {
  const [ref, setRef] = useState(initialRef || "");
  const [booking, setBooking] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [searched, setSearched] = useState(false);

  const lookup = async (value) => {
    const clean = value.trim().toUpperCase();
    if (!clean) {
      setError("Enter the reference from your confirmation.");
      return;
    }
    setLoading(true);
    setError("");
    setBooking(null);
    try {
      const b = await api.getBooking(clean);
      setBooking(b);
      setSearched(true);
    } catch (err) {
      setSearched(true);
      setError(err.status === 404 ? "We couldn't find a booking with that reference." : err.message);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (initialRef) lookup(initialRef);
  }, [initialRef]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className="mx-auto max-w-3xl px-5 py-14 sm:px-8">
      <p className="eyebrow">Track</p>
      <h1 className="display mt-2 text-3xl font-semibold text-bone-50">Find your booking</h1>
      <p className="mt-2 text-sm text-bone-500">
        Enter the reference from your confirmation email — it looks like <span className="text-bone-300">NL-7K2QMX</span>, or the chat booking ID such as <span className="text-bone-300">LBS-20261205210622-964</span>.
      </p>

      <form
        onSubmit={(e) => {
          e.preventDefault();
          lookup(ref);
        }}
        className="mt-6 flex gap-2"
      >
        <div className="relative flex-1">
          <SearchIcon className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-bone-500" />
          <input
            aria-label="Booking reference"
            className="field !pl-10 uppercase tracking-widest"
            placeholder="NL-XXXXXX"
            maxLength={40}
            value={ref}
            onChange={(e) => setRef(e.target.value)}
          />
        </div>
        <button type="submit" disabled={loading} className="btn-gold shrink-0">
          {loading ? <Spinner className="h-4 w-4" /> : "Find"}
        </button>
      </form>

      <div className="mt-6">
        {error && <Notice kind="error">{error}</Notice>}

        {!error && searched && !booking && !loading && (
          <div className="card">
            <EmptyState title="Nothing found yet" icon={<SearchIcon className="h-6 w-6" />}>
              Check the reference and try again, or call us on {company?.phone}.
            </EmptyState>
          </div>
        )}

        {booking && (
          <div className="card overflow-hidden">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-ink-700/70 bg-ink-950/40 px-6 py-4">
              <div>
                <p className="text-[11px] font-semibold uppercase tracking-[0.16em] text-bone-500">Reference</p>
                <p className="display text-xl font-semibold tracking-wide text-gold-300">{booking.reference}</p>
              </div>
              <StatusPill status={booking.status} size="lg" />
            </div>

            <div className="px-6 py-5">
              <Progress status={booking.status} />

              <dl className="mt-6 grid gap-5 sm:grid-cols-2">
                <Detail icon={<ClockIcon className="h-4 w-4" />} label="Pickup">
                  {formatDateTime(booking.pickup_at)}
                </Detail>
                <Detail icon={<PinIcon className="h-4 w-4" />} label="From">
                  {booking.pickup_location}
                </Detail>
                {booking.dropoff_location && (
                  <Detail icon={<PinIcon className="h-4 w-4" />} label="To">
                    {booking.dropoff_location}
                  </Detail>
                )}
                <Detail icon={<UsersIcon className="h-4 w-4" />} label="Vehicle">
                  {booking.vehicle_name}
                  {booking.hours > 0 ? ` · ${hoursLabel(booking.hours)}` : ""} ·{" "}
                  {serviceLabel(booking.service_type)}
                  {` · ${booking.passengers} passenger${booking.passengers === 1 ? "" : "s"}`}
                  {booking.large_luggage + booking.small_luggage > 0
                    ? ` · ${booking.large_luggage} large + ${booking.small_luggage} small bag${booking.large_luggage + booking.small_luggage === 1 ? "" : "s"}`
                    : ""}
                </Detail>
                {booking.flight_number && (
                  <Detail icon={<PlaneIcon className="h-4 w-4" />} label="Flight">
                    {booking.flight_number}
                    {booking.meet_and_greet ? " · Meet & Greet at arrivals" : ""}
                  </Detail>
                )}
                {!booking.flight_number && booking.meet_and_greet && (
                  <Detail icon={<PlaneIcon className="h-4 w-4" />} label="Meet &amp; Greet">
                    At the arrival hall with a name placard
                  </Detail>
                )}
                {booking.driver_name && (
                  <Detail icon={<UsersIcon className="h-4 w-4" />} label="Your chauffeur">
                    {booking.driver_name}
                  </Detail>
                )}
                <Detail icon={<BagIcon className="h-4 w-4" />} label="Estimated fare">
                  <span className="font-medium text-gold-300">
                    {money(booking.quoted_total_cents, booking.currency)}
                  </span>{" "}
                  <span className="text-bone-500">(subject to staff confirmation)</span>
                </Detail>
              </dl>

              {booking.notes && (
                <div className="mt-5 rounded-xl border border-ink-700/70 bg-ink-950/40 px-4 py-3">
                  <p className="text-[11px] font-semibold uppercase tracking-[0.14em] text-bone-500">Your notes</p>
                  <p className="mt-1 text-sm text-bone-300">{booking.notes}</p>
                </div>
              )}

              {booking.cross_border && (
                <div className="mt-3 rounded-xl border border-amber-500/30 bg-amber-500/[0.07] px-4 py-3 text-xs leading-relaxed text-amber-200">
                  This is a cross-border trip. Such trips are limited to licensed cross-border
                  taxis; our team will confirm vehicle eligibility before your trip.
                </div>
              )}
            </div>

            {policy?.waiting?.structured && (
              <div className="border-t border-ink-700/70 px-6 py-3">
                <p className="text-[11px] font-semibold uppercase tracking-[0.14em] text-bone-500">
                  Waiting at pickup
                </p>
                <p className="mt-1 text-xs leading-relaxed text-bone-400">
                  {booking.service_type === "airport_arrival"
                    ? `Arrival booking: ${policy.waiting.structured.airport_arrival.free_minutes} minutes free waiting from landing, then S$${policy.waiting.structured.airport_arrival.block_fee_sgd} per ${policy.waiting.structured.airport_arrival.block_minutes}-minute block (max ${policy.waiting.structured.airport_arrival.max_blocks} blocks).`
                    : `Point-to-point: ${policy.waiting.structured.point_to_point.free_minutes} minutes free waiting from your pickup time, then S$${policy.waiting.structured.point_to_point.block_fee_sgd} per ${policy.waiting.structured.point_to_point.block_minutes}-minute block (max ${policy.waiting.structured.point_to_point.max_blocks} blocks).`}
                </p>
              </div>
            )}
            <p className="border-t border-ink-700/70 bg-ink-950/40 px-6 py-3 text-xs text-bone-500">
              Need a change? Call {company?.phone} or email {company?.email} and quote your reference.
            </p>
          </div>
        )}
      </div>
    </div>
  );
}