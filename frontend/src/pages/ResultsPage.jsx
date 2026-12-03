import { useCallback, useEffect, useState } from "react";
import { api } from "../lib/api.js";
import { PASSCODE_KEY, PasscodeGate } from "../components/PasscodeGate.jsx";
import { Notice, Spinner, StatTile } from "../components/ui.jsx";

// Results: evidence for an AI awards nomination (SME AI Impact Awards, IMDA and SBF).
// Every number is computed from the booking app's records; test bookings are left out.
// The only typed-in numbers are the "before AI" baseline, which no system recorded.

const fmt = (v, unit = "") => (v === null || v === undefined ? "—" : `${v}${unit}`);
const money = (cents) => `S$${Math.round((cents || 0) / 100).toLocaleString()}`;
const share = (part, whole) => (whole ? `${Math.round((100 * part) / whole)}%` : "—");

function minutesLabel(m) {
  if (m === null || m === undefined) return "—";
  if (m < 60) return `${Math.round(m)} min`;
  return `${(m / 60).toFixed(1)} h`;
}

function nominationText(r) {
  const t = r.total;
  const b = r.baseline || {};
  const lines = [
    `Nanyang Limousine — AI booking and dispatch system, live since ${r.live_from} (${r.days_live} days).`,
    `Bookings handled: ${t.bookings}, of which ${share(t.from_chat, t.bookings)} came through the AI chat assistant and ${share(t.after_hours, t.bookings)} arrived outside office hours (Mon–Fri 9 am–6 pm).`,
    `Median time from booking to confirmed: ${minutesLabel(t.minutes_to_confirm)}${b.minutes_to_confirm ? ` (before AI: ${minutesLabel(Number(b.minutes_to_confirm))})` : ""}.`,
    `Median time from booking to driver assigned: ${minutesLabel(t.minutes_to_driver)}.`,
    `Drivers acknowledging before pickup: ${fmt(t.driver_ack_rate, "%")}; passengers: ${fmt(t.passenger_ack_rate, "%")}; drivers at the pickup point on time: ${fmt(t.driver_on_time_rate, "%")}.`,
    `Automated messages sent (confirmations, reminders, follow-ups): ${t.messages_sent}.`,
    `Exceptions raised to staff: ${t.cases} (${t.red_cases} urgent), median ${minutesLabel(t.minutes_to_resolve)} to resolve.`,
    t.ratings ? `Customer rating: ${t.average_rating} / 5 from ${t.ratings} ratings.` : null,
  ];
  return lines.filter(Boolean).join("\n");
}

function Baseline({ r, passcode, onSaved, onAuthError }) {
  const [values, setValues] = useState(() => ({ ...r.baseline }));
  const [liveFrom, setLiveFrom] = useState(r.live_from_set ? r.live_from : "");
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");

  const save = async () => {
    setBusy(true);
    setNote("");
    try {
      const clean = Object.fromEntries(
        Object.entries(values).map(([k, v]) => [k, v === "" || v === null || v === undefined ? null : Number(v)])
      );
      const next = await api.adminResultsSettings(passcode, { live_from: liveFrom || "", baseline: clean });
      onSaved(next);
      setNote("Saved.");
    } catch (e) {
      if (e.status === 401) onAuthError();
      else setNote(e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="card mt-6 px-5 py-5">
      <h2 className="display text-lg font-semibold text-bone-50">Before AI, and go-live date</h2>
      <p className="mt-1 text-sm text-bone-500">
        No system recorded how bookings were handled before, so type your best honest estimate once. The
        judges compare these with the measured figures above.
      </p>
      <label className="mt-4 block text-sm text-bone-200">
        Go-live date (first real customers; leave empty to start from the first non-test booking)
        <input type="date" value={liveFrom} onChange={(e) => setLiveFrom(e.target.value)} className="field mt-1 w-full" />
      </label>
      {Object.entries(r.baseline_fields).map(([key, label]) => (
        <label key={key} className="mt-3 block text-sm text-bone-200">
          {label}
          <input
            type="number"
            min="0"
            step="any"
            inputMode="decimal"
            value={values[key] ?? ""}
            onChange={(e) => setValues((v) => ({ ...v, [key]: e.target.value }))}
            className="field mt-1 w-full"
          />
        </label>
      ))}
      <div className="mt-4 flex items-center gap-3">
        <button type="button" onClick={save} disabled={busy} className="btn-gold">
          Save
        </button>
        {note && <span className="text-sm text-bone-500">{note}</span>}
      </div>
    </section>
  );
}

export default function ResultsPage() {
  const [passcode, setPasscode] = useState(() => localStorage.getItem(PASSCODE_KEY) || "");
  const [verified, setVerified] = useState(false);
  const [booting, setBooting] = useState(() => Boolean(localStorage.getItem(PASSCODE_KEY)));
  const [r, setR] = useState(null);
  const [error, setError] = useState("");
  const [copied, setCopied] = useState(false);

  const onAuthError = () => {
    localStorage.removeItem(PASSCODE_KEY);
    setVerified(false);
    setError("Your passcode is no longer valid.");
  };

  const load = useCallback(async (code) => {
    setError("");
    try {
      setR(await api.adminResults(code));
      setVerified(true);
      localStorage.setItem(PASSCODE_KEY, code);
    } catch (e) {
      if (e.status === 401) {
        localStorage.removeItem(PASSCODE_KEY);
        setVerified(false);
        setError("Your passcode is no longer valid.");
      } else setError(e.message);
    } finally {
      setBooting(false);
    }
  }, []);

  useEffect(() => {
    if (passcode) load(passcode);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  if (booting) {
    return (
      <div className="flex justify-center py-24">
        <Spinner className="h-6 w-6 text-gold-400" />
      </div>
    );
  }
  if (!verified) {
    return (
      <PasscodeGate
        title="Results"
        initialError={error}
        onUnlock={(code) => {
          setPasscode(code);
          load(code);
        }}
      />
    );
  }
  if (!r) return <Notice kind="error">{error || "Could not load the results."}</Notice>;

  const t = r.total;
  const sixMonths = r.days_live >= 183;

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(nominationText(r));
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopied(false);
    }
  };

  return (
    <div className="mx-auto max-w-5xl px-5 py-8 sm:px-8">
      <p className="eyebrow">Evidence for an AI awards nomination</p>
      <h1 className="display mt-1 text-3xl font-semibold text-bone-50">Results</h1>
      <p className="mt-2 text-sm text-bone-500">
        Computed from real bookings only. {r.test_bookings} test booking{r.test_bookings === 1 ? " is" : "s are"} left
        out; tick “Test booking” on the dispatch board for any new test.
      </p>
      {error && <Notice kind="error">{error}</Notice>}

      {!r.live_from ? (
        <Notice kind="info">
          No real bookings yet. Figures start with the first booking not marked as a test, or from the go-live date
          you set below.
        </Notice>
      ) : (
        <>
          <div className={`card mt-5 px-5 py-4 ${sixMonths ? "border-emerald-500/40" : ""}`}>
            <p className="text-sm text-bone-200">
              Live since <strong>{r.live_from}</strong> — <strong>{r.days_live}</strong> day{r.days_live === 1 ? "" : "s"}.{" "}
              {sixMonths
                ? "Six months of use reached: the awards' minimum."
                : `Six months of use (the awards' minimum) on ${r.six_months_on}.`}
            </p>
          </div>

          <div className="mt-5 grid grid-cols-2 gap-3 sm:grid-cols-4">
            <StatTile label="Bookings" value={t.bookings} hint={`${t.cancelled} cancelled · ${money(t.revenue_cents)}`} />
            <StatTile label="Via AI chat" value={share(t.from_chat, t.bookings)} hint={`${t.from_chat} bookings`} />
            <StatTile label="After hours" value={share(t.after_hours, t.bookings)} hint="outside Mon–Fri 9–6" />
            <StatTile label="To confirmed" value={minutesLabel(t.minutes_to_confirm)} hint="median, booking → confirmed" />
            <StatTile label="To driver" value={minutesLabel(t.minutes_to_driver)} hint="median, booking → driver" />
            <StatTile label="Driver acknowledged" value={fmt(t.driver_ack_rate, "%")} hint="before pickup" />
            <StatTile label="Passenger acknowledged" value={fmt(t.passenger_ack_rate, "%")} hint="before pickup" />
            <StatTile label="Driver on time" value={fmt(t.driver_on_time_rate, "%")} hint="pressed Arrived by pickup" />
            <StatTile label="Messages sent" value={t.messages_sent} hint="confirmations and reminders" />
            <StatTile label="Exceptions" value={t.cases} hint={`${t.red_cases} urgent · ${minutesLabel(t.minutes_to_resolve)} to resolve`} />
            <StatTile label="Rating" value={t.average_rating ? `${t.average_rating} / 5` : "—"} hint={`${t.ratings} ratings`} />
          </div>

          <section className="card mt-6 overflow-x-auto px-5 py-5">
            <h2 className="display text-lg font-semibold text-bone-50">Month by month</h2>
            <table className="mt-3 w-full min-w-[640px] text-left text-sm">
              <thead className="text-xs uppercase tracking-wider text-bone-500">
                <tr>
                  <th className="py-2 pr-3">Month</th>
                  <th className="py-2 pr-3">Bookings</th>
                  <th className="py-2 pr-3">Via chat</th>
                  <th className="py-2 pr-3">After hours</th>
                  <th className="py-2 pr-3">To confirmed</th>
                  <th className="py-2 pr-3">Driver ack</th>
                  <th className="py-2 pr-3">On time</th>
                  <th className="py-2 pr-3">Exceptions</th>
                </tr>
              </thead>
              <tbody className="text-bone-200">
                {r.months.map((m) => (
                  <tr key={m.label} className="border-t border-ink-800">
                    <td className="py-2 pr-3">{m.label}</td>
                    <td className="py-2 pr-3">{m.bookings}</td>
                    <td className="py-2 pr-3">{share(m.from_chat, m.bookings)}</td>
                    <td className="py-2 pr-3">{share(m.after_hours, m.bookings)}</td>
                    <td className="py-2 pr-3">{minutesLabel(m.minutes_to_confirm)}</td>
                    <td className="py-2 pr-3">{fmt(m.driver_ack_rate, "%")}</td>
                    <td className="py-2 pr-3">{fmt(m.driver_on_time_rate, "%")}</td>
                    <td className="py-2 pr-3">{m.cases}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>

          <section className="card mt-6 px-5 py-5">
            <h2 className="display text-lg font-semibold text-bone-50">Summary for the nomination form</h2>
            <pre className="mt-3 whitespace-pre-wrap text-sm text-bone-200">{nominationText(r)}</pre>
            <button type="button" onClick={copy} className="btn-ghost mt-3">
              {copied ? "Copied" : "Copy"}
            </button>
          </section>
        </>
      )}

      <Baseline r={r} passcode={passcode} onSaved={setR} onAuthError={onAuthError} />
    </div>
  );
}
