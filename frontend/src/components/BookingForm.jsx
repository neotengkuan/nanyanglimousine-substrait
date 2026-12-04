import { useEffect, useMemo, useState } from "react";
import { api } from "../lib/api.js";
import { defaultPickupLocal, money, hoursLabel } from "../lib/format.js";
import { SERVICE_LABELS, SERVICE_HINTS } from "../lib/labels.js";
import { Notice } from "./ui.jsx";
import { PlaneIcon } from "./Icons.jsx";
import QuotePanel from "./QuotePanel.jsx";

function useDebounced(value, delay = 350) {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), delay);
    return () => clearTimeout(t);
  }, [value, delay]);
  return v;
}

const CROSS_BORDER_LINK = "/cross-border";

export default function BookingForm({ fleet, policy, onSuccess, navigate }) {
  const [serviceType, setServiceType] = useState("point_to_point");
  const [vehicleKey, setVehicleKey] = useState(fleet?.vehicles[0]?.key ?? "");
  const [hours, setHours] = useState(String(fleet?.minimum_hours ?? 2));
  const [pickupAt, setPickupAt] = useState(defaultPickupLocal);
  const [addons, setAddons] = useState({
    meet_and_greet: false,
    infant_seat: false,
    booster_seat: false,
    bicycle_rack: false,
    card_payment: false,
  });
  // 4 Dec 2026: what the passenger asks of the driver, and their own answers.
  const [prefs, setPrefs] = useState({
    driver_gender_pref: "any",
    non_smoking_driver: false,
    passenger_gender: "",
    passenger_smoker: "",
  });
  const setPref = (k) => (e) =>
    setPrefs((p) => ({ ...p, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.value }));
  const [form, setForm] = useState({
    customer_name: "",
    customer_email: "",
    customer_phone: "",
    pickup_location: "",
    dropoff_location: "",
    passengers: "1",
    large_luggage: "0",
    small_luggage: "0",
    flight_number: "",
    notes: "",
  });
  const [quote, setQuote] = useState(null);
  const [quoteError, setQuoteError] = useState("");
  const [quoteLoading, setQuoteLoading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  const minHours = fleet?.minimum_hours ?? 2;
  const hoursNum = Number(hours) || minHours;
  const isHourly = serviceType === "hourly_charter";

  // Cross-border is detected from the destination using the keyword list in
  // knowledge.json, exactly as the file specifies.
  const crossBorder = useMemo(() => {
    const haystack = (form.dropoff_location || "").toLowerCase();
    const keys = fleet?.cross_border_destinations ?? [];
    return keys.some((k) => haystack.includes(k.toLowerCase()));
  }, [form.dropoff_location, fleet]);

  const draft = useMemo(
    () => ({
      vehicle_key: vehicleKey,
      service_type: serviceType,
      pickup_at: pickupAt,
      hours: isHourly ? hoursNum : 0,
      cross_border: crossBorder,
      ...addons,
    }),
    [vehicleKey, serviceType, pickupAt, isHourly, hoursNum, crossBorder, addons]
  );
  const quoteInput = useDebounced(draft);

  useEffect(() => {
    if (!quoteInput.vehicle_key || !quoteInput.pickup_at) return;
    const controller = new AbortController();
    setQuoteLoading(true);
    setQuoteError("");
    api
      .quote(quoteInput, controller.signal)
      .then((q) => setQuote(q))
      .catch((err) => {
        if (err.name === "AbortError") return;
        setQuote(null);
        setQuoteError(err.message);
      })
      .finally(() => {
        if (!controller.signal.aborted) setQuoteLoading(false);
      });
    return () => controller.abort();
  }, [quoteInput]);

  const set = (key) => (e) => setForm((f) => ({ ...f, [key]: e.target.value }));
  const toggleAddon = (key) => () => setAddons((a) => ({ ...a, [key]: !a[key] }));

  const vehicle = fleet?.vehicles.find((v) => v.key === vehicleKey);
  const capacity = fleet?.capacity;

  const passengerCount = Number(form.passengers) || 1;
  const largeCount = Number(form.large_luggage) || 0;
  const smallCount = Number(form.small_luggage) || 0;
  const passengerWarning = capacity && passengerCount > capacity.passengers;
  const luggageWarning =
    capacity && (largeCount > capacity.large_luggage || smallCount > capacity.small_luggage);

  const submit = async (e) => {
    e.preventDefault();
    setError("");
    setSubmitting(true);
    try {
      const result = await api.createBooking({
        customer_name: form.customer_name.trim(),
        customer_email: form.customer_email.trim(),
        customer_phone: form.customer_phone.trim(),
        vehicle_key: vehicleKey,
        service_type: serviceType,
        pickup_at: pickupAt,
        hours: isHourly ? hoursNum : 0,
        pickup_location: form.pickup_location.trim(),
        dropoff_location: form.dropoff_location.trim() || null,
        passengers: passengerCount,
        large_luggage: largeCount,
        small_luggage: smallCount,
        flight_number: serviceType === "airport_arrival" ? form.flight_number.trim() || null : null,
        cross_border: crossBorder,
        ...addons,
        driver_gender_pref: prefs.driver_gender_pref,
        non_smoking_driver: prefs.non_smoking_driver,
        passenger_gender: prefs.passenger_gender || null,
        passenger_smoker: prefs.passenger_smoker === "" ? null : prefs.passenger_smoker === "yes",
        notes: form.notes.trim() || null,
      });
      onSuccess(result);
    } catch (err) {
      setError(err.message);
    } finally {
      setSubmitting(false);
    }
  };

  const addonDefs = fleet?.add_ons ?? {};

  return (
    <form onSubmit={submit} className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_21rem]">
      <div className="space-y-6">
        {/* Service */}
        <section className="card p-6">
          <h2 className="display text-lg font-semibold text-bone-50">1 · Service</h2>
          <p className="mt-1 text-sm text-bone-500">What kind of trip is this?</p>
          <div className="mt-4 grid gap-3 sm:grid-cols-2">
            {fleet?.services.map((s) => (
              <button
                key={s.key}
                type="button"
                onClick={() => setServiceType(s.key)}
                aria-pressed={serviceType === s.key}
                className={`rounded-xl border px-4 py-3 text-left transition ${
                  serviceType === s.key
                    ? "border-gold-500/70 bg-gold-500/[0.07]"
                    : "border-ink-700 bg-ink-950/40 hover:border-ink-600"
                }`}
              >
                <span className="block text-sm font-medium text-bone-50">{s.name}</span>
                <span className="mt-0.5 block text-xs text-bone-500">
                  {SERVICE_HINTS[s.key] ?? s.description ?? ""}
                </span>
              </button>
            ))}
          </div>
        </section>

        {/* Trip */}
        <section className="card p-6">
          <h2 className="display text-lg font-semibold text-bone-50">2 · Your trip</h2>

          <div className="mt-5 grid gap-4 sm:grid-cols-2">
            <div>
              <label htmlFor="pickup_at" className="label">
                {serviceType === "airport_arrival" ? "Landing date & time" : "Pickup date & time"}
              </label>
              <input
                id="pickup_at"
                type="datetime-local"
                required
                className="field"
                value={pickupAt}
                onChange={(e) => setPickupAt(e.target.value)}
              />
            </div>

            {isHourly ? (
              <div>
                <label htmlFor="hours" className="label">
                  Hours of hire <span className="text-bone-500">(min {hoursLabel(minHours)})</span>
                </label>
                <div className="flex items-stretch gap-2">
                  <button
                    type="button"
                    aria-label="Fewer hours"
                    onClick={() => setHours(String(Math.max(minHours, hoursNum - 1)))}
                    disabled={hoursNum <= minHours}
                    className="btn-ghost !px-3.5 !py-0"
                  >
                    −
                  </button>
                  <input
                    id="hours"
                    type="number"
                    min={minHours}
                    max={24}
                    step="1"
                    required
                    className="field text-center tabular-nums"
                    value={hours}
                    onChange={(e) => setHours(e.target.value)}
                    onBlur={() => setHours(String(Math.min(24, Math.max(minHours, Number(hours) || minHours))))}
                  />
                  <button
                    type="button"
                    aria-label="More hours"
                    onClick={() => setHours(String(Math.min(24, hoursNum + 1)))}
                    disabled={hoursNum >= 24}
                    className="btn-ghost !px-3.5 !py-0"
                  >
                    +
                  </button>
                </div>
              </div>
            ) : (
              <div className="flex items-end">
                <p className="text-xs leading-relaxed text-bone-500">
                  {serviceType === "airport_arrival"
                    ? "Priced from your flight landing time — 60 minutes of free waiting is included."
                    : "Priced as a single transfer. Long-distance beyond the included distance is confirmed by staff."}
                </p>
              </div>
            )}

            <div className={serviceType === "airport_arrival" ? "" : "sm:col-span-2"}>
              <label htmlFor="pickup_location" className="label">
                Pickup address
              </label>
              <input
                id="pickup_location"
                required
                maxLength={255}
                className="field"
                placeholder="e.g. Marina Bay Sands, Tower 3 lobby"
                value={form.pickup_location}
                onChange={set("pickup_location")}
              />
            </div>

            {serviceType === "airport_arrival" && (
              <div>
                <label htmlFor="flight_number" className="label">
                  Flight number
                </label>
                <input
                  id="flight_number"
                  maxLength={20}
                  className="field"
                  placeholder="e.g. SQ 318"
                  value={form.flight_number}
                  onChange={set("flight_number")}
                />
              </div>
            )}

            <div className="sm:col-span-2">
              <label htmlFor="dropoff_location" className="label">
                Destination <span className="font-normal text-bone-500">(optional here — staff confirm the route)</span>
              </label>
              <input
                id="dropoff_location"
                maxLength={255}
                className="field"
                placeholder="e.g. Changi Airport Terminal 3"
                value={form.dropoff_location}
                onChange={set("dropoff_location")}
              />
              {crossBorder && (
                <p className="mt-2 flex flex-wrap items-center gap-x-1.5 text-xs text-amber-300">
                  <PlaneIcon className="h-3.5 w-3.5" />
                  This crosses into Malaysia.
                  <a
                    href={CROSS_BORDER_LINK}
                    onClick={(e) => {
                      e.preventDefault();
                      navigate?.(CROSS_BORDER_LINK);
                    }}
                    className="underline decoration-amber-400/40 underline-offset-2 hover:text-amber-200"
                  >
                    Why this matters for pricing
                  </a>
                </p>
              )}
            </div>
          </div>
        </section>

        {/* Vehicle */}
        <section className="card p-6">
          <h2 className="display text-lg font-semibold text-bone-50">3 · Vehicle</h2>
          <p className="mt-1 text-sm text-bone-500">
            {capacity
              ? `Both cars seat up to ${capacity.passengers} passengers and carry ${capacity.large_luggage} large + ${capacity.small_luggage} small bags.`
              : "Choose your car."}
          </p>
          <div className="mt-4 grid gap-3 sm:grid-cols-2">
            {fleet?.vehicles.map((v) => (
              <button
                key={v.key}
                type="button"
                onClick={() => setVehicleKey(v.key)}
                aria-pressed={v.key === vehicleKey}
                className={`rounded-xl border px-4 py-3 text-left transition ${
                  v.key === vehicleKey
                    ? "border-gold-500/70 bg-gold-500/[0.07]"
                    : "border-ink-700 bg-ink-950/40 hover:border-ink-600"
                }`}
              >
                <span className="block text-sm font-medium text-bone-50">{v.name}</span>
                <span className="mt-0.5 block text-xs text-bone-500">
                  from {money(v.prices.point_to_point * 100, fleet.currency)} · hourly from{" "}
                  {money(v.prices.hourly_charter_from * 100, fleet.currency)}
                </span>
              </button>
            ))}
          </div>
        </section>

        {/* Passengers & luggage */}
        <section className="card p-6">
          <h2 className="display text-lg font-semibold text-bone-50">4 · Passengers &amp; luggage</h2>
          <div className="mt-4 grid gap-4 sm:grid-cols-3">
            <div>
              <label htmlFor="passengers" className="label">
                Passengers
              </label>
              <input
                id="passengers"
                type="number"
                min="1"
                max="12"
                className="field"
                value={form.passengers}
                onChange={set("passengers")}
              />
            </div>
            <div>
              <label htmlFor="large_luggage" className="label">
                Large bags
              </label>
              <input
                id="large_luggage"
                type="number"
                min="0"
                max="12"
                className="field"
                value={form.large_luggage}
                onChange={set("large_luggage")}
              />
            </div>
            <div>
              <label htmlFor="small_luggage" className="label">
                Small bags
              </label>
              <input
                id="small_luggage"
                type="number"
                min="0"
                max="12"
                className="field"
                value={form.small_luggage}
                onChange={set("small_luggage")}
              />
            </div>
          </div>

          {(passengerWarning || luggageWarning) && (
            <div className="mt-3">
              <Notice kind="warn">
                {passengerWarning && (
                  <p>
                    More than {capacity.passengers} passengers may need a larger or additional
                    vehicle — our team will confirm.
                  </p>
                )}
                {luggageWarning && (
                  <p className={passengerWarning ? "mt-1" : ""}>
                    The usual luggage capacity is {capacity.statement_en} Vehicle fit is subject
                    to staff confirmation.
                  </p>
                )}
              </Notice>
            </div>
          )}
        </section>

        {/* Add-ons */}
        <section className="card p-6">
          <h2 className="display text-lg font-semibold text-bone-50">5 · Add-ons</h2>
          <p className="mt-1 text-sm text-bone-500">
            Optional extras, each at the price our team publishes.
          </p>
          <div className="mt-4 space-y-2">
            {[
              ["meet_and_greet", addonDefs.meet_and_greet, "Meet & Greet"],
              ["infant_seat", addonDefs.infant_seat, "Infant seat"],
              ["booster_seat", addonDefs.booster_seat, "Child / booster seat"],
              ["bicycle_rack", addonDefs.bicycle_rack, "Bicycle rack"],
              ["card_payment", addonDefs.card_service_fee, "Paying by card"],
            ].map(([key, def, label]) => {
              if (!def) return null;
              const price =
                def.amount_sgd !== undefined
                  ? money(def.amount_sgd * 100, fleet.currency)
                  : def.percentage !== undefined
                  ? `${def.percentage}%`
                  : "";
              return (
                <label
                  key={key}
                  className={`flex cursor-pointer items-start gap-3 rounded-xl border px-4 py-2.5 transition ${
                    addons[key]
                      ? "border-gold-500/60 bg-gold-500/[0.06]"
                      : "border-ink-700 bg-ink-950/40 hover:border-ink-600"
                  }`}
                >
                  <input
                    type="checkbox"
                    checked={addons[key]}
                    onChange={toggleAddon(key)}
                    className="mt-0.5 h-4 w-4 accent-gold-500"
                  />
                  <span className="flex-1">
                    <span className="flex items-baseline justify-between gap-2 text-sm font-medium text-bone-100">
                      <span>{label}</span>
                      <span className="shrink-0 text-xs text-bone-400">{price}</span>
                    </span>
                    {def.rule_en && (
                      <span className="mt-0.5 block text-xs leading-relaxed text-bone-500">
                        {def.rule_en}
                      </span>
                    )}
                  </span>
                </label>
              );
            })}
          </div>
        </section>

        {/* Driver preferences (4 Dec 2026) */}
        <section className="card p-6">
          <h2 className="display text-lg font-semibold text-bone-50">Driver preferences</h2>
          <p className="mt-1 text-sm text-bone-500">Optional. We offer the trip only to drivers who match.</p>
          <div className="mt-4 grid gap-4 sm:grid-cols-2">
            <div>
              <label htmlFor="driver_gender_pref" className="label">Driver</label>
              <select id="driver_gender_pref" className="field" value={prefs.driver_gender_pref} onChange={setPref("driver_gender_pref")}>
                <option value="any">No preference</option>
                <option value="female">Lady driver</option>
                <option value="male">Male driver</option>
              </select>
            </div>
            <label className="flex items-center gap-2 pt-6 text-sm text-bone-200">
              <input type="checkbox" className="h-4 w-4 accent-gold-500" checked={prefs.non_smoking_driver} onChange={setPref("non_smoking_driver")} />
              Non-smoking driver
            </label>
            <div>
              <label htmlFor="passenger_gender" className="label">Passenger (main traveller)</label>
              <select id="passenger_gender" className="field" value={prefs.passenger_gender} onChange={setPref("passenger_gender")}>
                <option value="">Prefer not to say</option>
                <option value="female">Female</option>
                <option value="male">Male</option>
              </select>
            </div>
            <div>
              <label htmlFor="passenger_smoker" className="label">Does the passenger smoke?</label>
              <select id="passenger_smoker" className="field" value={prefs.passenger_smoker} onChange={setPref("passenger_smoker")}>
                <option value="">Prefer not to say</option>
                <option value="no">Non-smoker</option>
                <option value="yes">Smoker</option>
              </select>
            </div>
          </div>
        </section>

        {/* Contact */}
        <section className="card p-6">
          <h2 className="display text-lg font-semibold text-bone-50">6 · Your details</h2>
          <div className="mt-5 grid gap-4 sm:grid-cols-2">
            <div className="sm:col-span-2">
              <label htmlFor="customer_name" className="label">
                Full name
              </label>
              <input
                id="customer_name"
                required
                maxLength={120}
                autoComplete="name"
                className="field"
                value={form.customer_name}
                onChange={set("customer_name")}
              />
            </div>
            <div>
              <label htmlFor="customer_email" className="label">
                Email
              </label>
              <input
                id="customer_email"
                type="email"
                required
                maxLength={254}
                autoComplete="email"
                className="field"
                value={form.customer_email}
                onChange={set("customer_email")}
              />
            </div>
            <div>
              <label htmlFor="customer_phone" className="label">
                Mobile
              </label>
              <input
                id="customer_phone"
                type="tel"
                required
                maxLength={40}
                autoComplete="tel"
                className="field"
                placeholder="+65 9123 4567"
                value={form.customer_phone}
                onChange={set("customer_phone")}
              />
            </div>
            <div className="sm:col-span-2">
              <label htmlFor="notes" className="label">
                Special requests <span className="font-normal text-bone-500">(optional)</span>
              </label>
              <textarea
                id="notes"
                rows={3}
                maxLength={1000}
                className="field resize-none"
                placeholder="Child ages and heights, preferred route, accessibility needs…"
                value={form.notes}
                onChange={set("notes")}
              />
            </div>
          </div>
        </section>

        {error && <Notice kind="error">{error}</Notice>}
      </div>

      <aside className="lg:sticky lg:top-24 lg:self-start">
        <QuotePanel
          quote={quote}
          loading={quoteLoading}
          error={quoteError}
          vehicleName={vehicle?.name}
          currency={fleet?.currency}
        />

        <button
          type="submit"
          disabled={submitting || !quote || !!quoteError}
          className="btn-gold mt-4 w-full !py-3"
        >
          {submitting
            ? "Sending request…"
            : quote
            ? `Request this booking · ${money(quote.total_cents, quote.currency)}`
            : "Request this booking"}
        </button>
        <p className="mt-2.5 text-center text-[11px] leading-relaxed text-bone-500">
          {policy?.staff_confirmation ??
            "Final price, vehicle, driver, timing and booking confirmation are subject to staff confirmation."}
        </p>
      </aside>
    </form>
  );
}

export { SERVICE_LABELS };