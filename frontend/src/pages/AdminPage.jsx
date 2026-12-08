import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../lib/api.js";
import { formatTime, formatDate, money, hoursLabel, statusMeta } from "../lib/format.js";
import { serviceLabel } from "../lib/labels.js";
import { StatusPill, StatTile, Notice, Spinner, EmptyState } from "../components/ui.jsx";
import { PASSCODE_KEY, PasscodeGate } from "../components/PasscodeGate.jsx";
import { UsersIcon } from "../components/Icons.jsx";
import { RefreshIcon, SearchIcon, ClockIcon, PinIcon, PhoneIcon, CarIcon } from "../components/Icons.jsx";

const TABS = ["all", "pending", "confirmed", "in_progress", "completed", "cancelled"];

const NEXT_ACTION = {
  pending: { to: "confirmed", label: "Confirm" },
  confirmed: { to: "in_progress", label: "Dispatch" },
  in_progress: { to: "completed", label: "Complete" },
};

const CONFIRM_MOVE = {
  completed: "Mark {ref} as completed? Reminders and checks stop for it.",
  cancelled: "Cancel {ref}? Reminders and checks stop for it.",
  confirmed: null,
};

function BookingRow({ booking, passcode, onUpdated, onAuthError }) {
  const [busy, setBusy] = useState(false);
  const [driver, setDriver] = useState(booking.driver_name || "");
  const [driverPhone, setDriverPhone] = useState(booking.driver_phone || "");
  const [driverEmail, setDriverEmail] = useState(booking.driver_email || "");
  const [driverPlate, setDriverPlate] = useState(booking.driver_plate || "");
  const [err, setErr] = useState("");

  const patch = async (payload) => {
    setBusy(true);
    setErr("");
    try {
      const updated = await api.adminUpdate(passcode, booking.id, payload);
      onUpdated(updated);
    } catch (e) {
      if (e.status === 401) onAuthError();
      else setErr(e.message);
    } finally {
      setBusy(false);
    }
  };

  // The gold button changes in place (Confirm -> Dispatch -> Complete), so a double tap could
  // finish a trip by mistake; a completed or cancelled booking gets no reminders. Ask first.
  const move = (to) => {
    const question = CONFIRM_MOVE[to];
    if (question && !window.confirm(question.replace("{ref}", booking.reference))) return;
    // 8 Dec 2026: driver details typed but not saved go with the status, in the same save, so
    // Confirm or Dispatch never leaves them behind (the emails and Power Automate need them).
    patch({ status: to, ...unsavedDriver() });
  };

  const unsavedDriver = () => {
    const out = {};
    if (driver !== (booking.driver_name || "")) out.driver_name = driver;
    if (driverPhone !== (booking.driver_phone || "")) out.driver_phone = driverPhone;
    if (driverEmail !== (booking.driver_email || "")) out.driver_email = driverEmail;
    if (driverPlate !== (booking.driver_plate || "")) out.driver_plate = driverPlate;
    return out;
  };

  const next = NEXT_ACTION[booking.status];
  const meta = statusMeta(booking.status);

  return (
    <li className="card p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <span className="display text-base font-semibold tracking-wide text-gold-300">{booking.reference}</span>
            <StatusPill status={booking.status} />
          </div>
          <p className="mt-1.5 text-sm font-medium text-bone-100">
            {booking.vehicle_name}
            <span className="font-normal text-bone-500">
              {" · "}{serviceLabel(booking.service_type)}
              {booking.hours > 0 ? ` · ${hoursLabel(booking.hours)}` : ""}
              {" · "}{money(booking.quoted_total_cents, booking.currency)}
            </span>
          </p>
        </div>
        <div className="text-right">
          <p className="text-sm font-medium text-bone-100">{formatTime(booking.pickup_at)}</p>
          <p className="text-xs text-bone-500">{formatDate(booking.pickup_at)}</p>
        </div>
      </div>

      <div className="mt-3 grid gap-1.5 text-xs text-bone-400 sm:grid-cols-2">
        <span className="flex items-start gap-1.5">
          <PinIcon className="mt-px h-3.5 w-3.5 shrink-0 text-bone-500" />
          <span className="truncate">{booking.pickup_location}</span>
        </span>
        <span className="flex items-start gap-1.5">
          <PhoneIcon className="mt-px h-3.5 w-3.5 shrink-0 text-bone-500" />
          <span className="truncate">
            {booking.customer_name} · {booking.customer_phone}
          </span>
        </span>
      </div>

      {booking.source && /site/i.test(booking.source) && (
        <div className="mt-2 flex flex-wrap gap-1.5">
          <span
            className={
              /classic/i.test(booking.source)
                ? "pill border-violet-400/40 bg-violet-400/10 text-violet-200"
                : "pill border-teal-400/40 bg-teal-400/10 text-teal-200"
            }
            title={booking.source}
          >
            {/classic/i.test(booking.source) ? "Classic site" : "AWS site"}
          </span>
        </div>
      )}
      {(booking.cross_border ||
        booking.meet_and_greet ||
        booking.infant_seat ||
        booking.booster_seat ||
        booking.bicycle_rack ||
        booking.flight_number) && (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {booking.cross_border && (
            <span className="pill border-amber-400/40 bg-amber-400/10 text-amber-300">Cross-border</span>
          )}
          {booking.flight_number && (
            <span className="pill border-ink-600 bg-ink-800/60 text-bone-300">Flight {booking.flight_number}</span>
          )}
          {booking.meet_and_greet && (
            <span className="pill border-ink-600 bg-ink-800/60 text-bone-300">Meet &amp; Greet</span>
          )}
          {booking.infant_seat && (
            <span className="pill border-ink-600 bg-ink-800/60 text-bone-300">Infant seat</span>
          )}
          {booking.booster_seat && (
            <span className="pill border-ink-600 bg-ink-800/60 text-bone-300">Booster seat</span>
          )}
          {booking.bicycle_rack && (
            <span className="pill border-ink-600 bg-ink-800/60 text-bone-300">Bicycle rack</span>
          )}
        </div>
      )}
      {(booking.driver_gender_pref !== "any" || booking.non_smoking_driver) && (
        <div className="mt-2 flex flex-wrap gap-1.5">
          {booking.driver_gender_pref === "female" && (
            <span className="pill border-rose-400/40 bg-rose-400/10 text-rose-200">Lady driver</span>
          )}
          {booking.driver_gender_pref === "male" && (
            <span className="pill border-sky-400/40 bg-sky-400/10 text-sky-200">Male driver</span>
          )}
          {booking.non_smoking_driver && (
            <span className="pill border-emerald-400/40 bg-emerald-400/10 text-emerald-200">Non-smoking driver</span>
          )}
        </div>
      )}

      {booking.notes && (
        <p className="mt-2 rounded-lg bg-ink-950/60 px-3 py-2 text-xs text-bone-400">
          <span className="text-bone-500">Note: </span>
          {booking.notes}
        </p>
      )}

      <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-ink-700/60 pt-3">
        {next && (
          <button type="button" onClick={() => move(next.to)} disabled={busy} className="btn-gold !px-3.5 !py-1.5 !text-xs">
            {next.label}
          </button>
        )}
        {(booking.status === "completed" || booking.status === "cancelled") && (
          <button type="button" onClick={() => move("confirmed")} disabled={busy} className="btn-ghost !px-3 !py-1.5 !text-xs">
            Reopen
          </button>
        )}
        {booking.status !== "cancelled" && booking.status !== "completed" && (
          <button
            type="button"
            onClick={() => move("cancelled")}
            disabled={busy}
            className="btn-ghost !px-3 !py-1.5 !text-xs"
          >
            Cancel
          </button>
        )}

        <div className="ml-auto flex flex-wrap items-center gap-1.5">
          <input
            aria-label={`Driver for ${booking.reference}`}
            placeholder="Assign driver…"
            className="field !w-36 !px-2.5 !py-1.5 !text-xs"
            value={driver}
            onChange={(e) => setDriver(e.target.value)}
          />
          <input
            aria-label={`Driver phone for ${booking.reference}`}
            placeholder="+65 phone"
            inputMode="tel"
            className="field !w-32 !px-2.5 !py-1.5 !text-xs"
            value={driverPhone}
            onChange={(e) => setDriverPhone(e.target.value)}
          />
          <input
            aria-label={`Driver email for ${booking.reference}`}
            placeholder="driver@email"
            type="email"
            className="field !w-40 !px-2.5 !py-1.5 !text-xs"
            value={driverEmail}
            onChange={(e) => setDriverEmail(e.target.value)}
          />
          <input
            aria-label={`Car plate for ${booking.reference}`}
            placeholder="Car plate"
            autoCapitalize="characters"
            className="field !w-28 !px-2.5 !py-1.5 !text-xs uppercase"
            value={driverPlate}
            onChange={(e) => setDriverPlate(e.target.value)}
          />
          <button
            type="button"
            onClick={() =>
              patch({ driver_name: driver, driver_phone: driverPhone, driver_email: driverEmail,
                      driver_plate: driverPlate })
            }
            disabled={
              busy ||
              (driver === (booking.driver_name || "") &&
                driverPhone === (booking.driver_phone || "") &&
                driverEmail === (booking.driver_email || "") &&
                driverPlate === (booking.driver_plate || ""))
            }
            className="btn-ghost !px-3 !py-1.5 !text-xs"
          >
            Save
          </button>
        </div>
      </div>

      {/* Gender and smoking (4 Dec 2026): staff fill these in for a chat booking or a phone call. */}
      <div className="mt-3 flex flex-wrap items-center gap-2 text-xs text-bone-500">
        <label className="flex items-center gap-1">
          Driver
          <select className="field !w-auto !py-1 !text-xs" disabled={busy} value={booking.driver_gender_pref || "any"}
            onChange={(e) => patch({ driver_gender_pref: e.target.value })}>
            <option value="any">any gender</option>
            <option value="female">lady driver</option>
            <option value="male">male driver</option>
          </select>
        </label>
        <label className="flex items-center gap-1">
          <input type="checkbox" checked={Boolean(booking.non_smoking_driver)} disabled={busy}
            onChange={(e) => patch({ non_smoking_driver: e.target.checked })} />
          non-smoking driver
        </label>
        <label className="flex items-center gap-1">
          Passenger
          <select className="field !w-auto !py-1 !text-xs" disabled={busy} value={booking.passenger_gender || "unknown"}
            onChange={(e) => patch({ passenger_gender: e.target.value })}>
            <option value="unknown">gender not said</option>
            <option value="female">female</option>
            <option value="male">male</option>
          </select>
          <select className="field !w-auto !py-1 !text-xs" disabled={busy}
            value={booking.passenger_smoker === true ? "yes" : booking.passenger_smoker === false ? "no" : "unknown"}
            onChange={(e) => patch({ passenger_smoker: e.target.value })}>
            <option value="unknown">smoking not said</option>
            <option value="no">non-smoker</option>
            <option value="yes">smoker</option>
          </select>
        </label>
      </div>
      <label className="mt-2 flex w-fit items-center gap-1.5 text-xs text-bone-500">
        <input
          type="checkbox"
          checked={Boolean(booking.test_booking)}
          disabled={busy}
          onChange={(e) => patch({ test_booking: e.target.checked })}
        />
        Test booking (left out of Results)
      </label>
      {booking.driver_name && (
        <p className="mt-2 flex items-center gap-1.5 text-xs text-bone-500">
          <CarIcon className="h-3.5 w-3.5" /> Chauffeur: <span className="text-bone-300">{booking.driver_name}</span>
        </p>
      )}
      {!booking.driver_name && ["pending", "confirmed"].includes(booking.status) && (
        <DriverOffers booking={booking} passcode={passcode} onAuthError={onAuthError} />
      )}
      <AckLinks booking={booking} passcode={passcode} onAuthError={onAuthError} />
      {err && <p className="mt-2 text-xs text-rose-300">{err}</p>}
      {busy && <Spinner className="mt-2 h-3 w-3 text-gold-400" />}
    </li>
  );
}

// Batch job offers (4 Dec 2026): 5 drivers by priority rank, the next 5 two minutes later,
// up to 10 batches, until one accepts. Only drivers whose own answers fit the booking.
const OFFER_RESPONSE = { pending: "waiting", accepted: "ACCEPTED", declined: "declined", withdrawn: "closed" };

function DriverOffers({ booking, passcode, onAuthError }) {
  const [st, setSt] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // A ref, not a dependency: the parent passes a new function each render, which would
  // re-run the load effect in a loop (the same fix as the Cases page's WhatsApp panel).
  const authRef = useRef(onAuthError);
  authRef.current = onAuthError;

  const load = useCallback(async () => {
    try {
      setSt(await api.adminOffers(passcode, booking.id));
    } catch (e) {
      if (e.status === 401) authRef.current();
    }
  }, [passcode, booking.id]);

  useEffect(() => {
    load();
  }, [load]);
  useEffect(() => {
    if (!st?.active) return undefined;
    const id = setInterval(load, 20000);
    return () => clearInterval(id);
  }, [st?.active, load]);

  const run = async (fn) => {
    setBusy(true);
    setError("");
    try {
      setSt(await fn());
    } catch (e) {
      if (e.status === 401) onAuthError();
      else setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mt-3 rounded-lg bg-ink-950/60 p-3 text-xs text-bone-300">
      <div className="flex flex-wrap items-center gap-3">
        {st?.active ? (
          <>
            <span>
              Offering to drivers: batch {st.batches}, {st.offers.length} driver{st.offers.length === 1 ? "" : "s"} so far
            </span>
            <button type="button" disabled={busy} className="underline" onClick={() => run(() => api.adminStopOffers(passcode, booking.id))}>
              Stop offers
            </button>
          </>
        ) : (
          <button type="button" disabled={busy} className="btn-ghost !px-3 !py-1.5 !text-xs" onClick={() => run(() => api.adminStartOffers(passcode, booking.id))}>
            {st?.offers?.length ? "Offer to drivers again" : "Offer to drivers"}
          </button>
        )}
      </div>
      {error && <p className="mt-2 text-rose-300">{error}</p>}
      {st?.offers?.length > 0 && (
        <ul className="mt-2 space-y-0.5">
          {st.offers.map((o, i) => (
            <li key={i}>
              Batch {o.batch} · {o.driver} · {OFFER_RESPONSE[o.response] || o.response}
              {o.email === "failed" ? " · email failed" : o.email === "no_email" ? " · no email (WhatsApp only)" : ""}
            </li>
          ))}
        </ul>
      )}
      {st?.active && <p className="mt-2 text-bone-500">The WhatsApp links for each offer are on the Cases page.</p>}
    </div>
  );
}

// Every booking has its two acknowledgement links, whether or not it raised a case. They
// are minted on first view (lazily, so booking creation stays untouched).
function AckLinks({ booking, passcode, onAuthError }) {
  const [open, setOpen] = useState(false);
  const [links, setLinks] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState("");

  const load = async () => {
    setBusy(true);
    setError("");
    try {
      setLinks(await api.adminAckLinks(passcode, booking.id));
    } catch (e) {
      if (e.status === 401) onAuthError();
      else setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  const resend = async (role) => {
    setBusy(true);
    setError("");
    try {
      setLinks(await api.adminResend(passcode, booking.id, role));
    } catch (e) {
      if (e.status === 401) onAuthError();
      else setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  const toggle = () => {
    const next = !open;
    setOpen(next);
    if (next && !links && !busy) load();
  };

  const copy = async (which, url) => {
    try {
      await navigator.clipboard.writeText(url);
      setCopied(which);
      setTimeout(() => setCopied(""), 1500);
    } catch {
      setError("Could not copy — select the link and copy it manually.");
    }
  };

  return (
    <div className="mt-2">
      <button type="button" onClick={toggle} className="text-xs text-bone-500 underline-offset-2 hover:text-bone-300 hover:underline">
        {open ? "Hide acknowledgement links" : "Acknowledgement links and emails"}
      </button>
      {open && (
        <div className="mt-2 space-y-2 rounded-lg bg-ink-950/60 p-3">
          {busy && <Spinner className="h-3 w-3 text-gold-400" />}
          {error && <p className="text-xs text-rose-300">{error}</p>}
          {links &&
            ["driver", "passenger"].map((role) => (
              <div key={role} className="text-xs">
                <p className="capitalize text-bone-500">{role}</p>
                <div className="mt-1 flex items-start gap-2">
                  <code className="min-w-0 flex-1 break-all text-bone-300">{links[role] || "—"}</code>
                  {links[role] && (
                    <button
                      type="button"
                      onClick={() => copy(role, links[role])}
                      className="btn-ghost shrink-0 !px-2 !py-1 !text-[10px]"
                    >
                      {copied === role ? "Copied" : "Copy"}
                    </button>
                  )}
                </div>
              </div>
            ))}
          {links && links.messages && links.messages.length > 0 && (
            <div className="border-t border-ink-700/60 pt-2 text-xs">
              <p className="text-bone-500">Emails for this booking</p>
              <ul className="mt-1 space-y-1">
                {links.messages.map((m) => (
                  <li key={m.label} className="flex flex-wrap items-center gap-2">
                    <span className="text-bone-300">{m.label}:</span>
                    {m.state === "sent" ? (
                      <span className="text-emerald-300">sent {m.at ? m.at.replace("T", " ").slice(0, 16) : ""}</span>
                    ) : m.state === "failed" ? (
                      <span className="text-rose-300" title={m.error || undefined}>failed: {m.error || "unknown error"}</span>
                    ) : (
                      <span className="text-bone-500">not sent</span>
                    )}
                  </li>
                ))}
              </ul>
              <div className="mt-2 flex flex-wrap gap-2">
                {["driver", "passenger"].map((role) => (
                  <button key={role} type="button" disabled={busy} onClick={() => resend(role)}
                    className="btn-ghost !px-2 !py-1 !text-[10px]">
                    Resend to {role}
                  </button>
                ))}
              </div>
            </div>
          )}
          <p className="text-[11px] text-bone-500">
            Links work until 2 hours after pickup. The driver's page also confirms arrival
            from 30 minutes before pickup.
          </p>
        </div>
      )}
    </div>
  );
}

function MemoryPanel({ passcode, onAuthError }) {
  const [rows, setRows] = useState(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");

  const load = useCallback(async () => {
    setBusy(true);
    setErr("");
    try {
      const d = await api.adminMemory(passcode);
      setRows(d);
    } catch (e) {
      if (e.status === 401) onAuthError();
      else setErr(e.message);
    } finally {
      setBusy(false);
    }
  }, [passcode, onAuthError]);

  useEffect(() => { load(); }, [load]);

  const remove = async (row) => {
    if (!window.confirm(
      `Delete the saved details for ${row.phone_masked}? This cannot be undone.`
    )) return;
    setBusy(true); setErr(""); setMsg("");
    try {
      const r = await api.adminDeleteMemory(passcode, row.phone_key);
      setMsg(r.deleted ? `Deleted ${row.phone_masked}.` : `Nothing to delete for ${row.phone_masked}.`);
      await load();
    } catch (e) {
      if (e.status === 401) onAuthError();
      else setErr(e.message);
    } finally {
      setBusy(false);
    }
  };

  const purge = async () => {
    setBusy(true); setErr(""); setMsg("");
    try {
      const r = await api.adminPurgeMemory(passcode);
      setMsg(
        `Removed ${r.deleted} record${r.deleted === 1 ? "" : "s"} unused since before ${r.cutoff.slice(0, 10)} (${r.retention_months}-month retention).`
      );
      await load();
    } catch (e) {
      if (e.status === 401) onAuthError();
      else setErr(e.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="mt-10">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <p className="eyebrow">Chat memory</p>
          <h2 className="display mt-1.5 text-xl font-semibold text-bone-50">Saved customer details</h2>
          <p className="mt-1 max-w-lg text-xs leading-relaxed text-bone-500">
            What the booking assistant remembers, saved only when a customer agreed. Numbers
            are shown masked. Records unused for 12 months are removed by the retention rule.
          </p>
        </div>
        <button type="button" onClick={purge} disabled={busy} className="btn-ghost !py-2 !text-xs">
          Apply retention now
        </button>
      </div>

      {msg && <div className="mt-3"><Notice kind="success">{msg}</Notice></div>}
      {err && <div className="mt-3"><Notice kind="error">{err}</Notice></div>}

      {rows && rows.rows.length === 0 && (
        <div className="card mt-3">
          <EmptyState title="Nothing saved yet" icon={<UsersIcon className="h-6 w-6" />}>
            A row appears here only after a customer asks the assistant to remember them.
          </EmptyState>
        </div>
      )}

      {rows && rows.rows.length > 0 && (
        <div className="card mt-3 overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead>
              <tr className="border-b border-ink-700/70 text-[11px] uppercase tracking-[0.14em] text-bone-500">
                <th className="px-4 py-2.5 font-semibold">Phone</th>
                <th className="px-4 py-2.5 font-semibold">Name</th>
                <th className="px-4 py-2.5 font-semibold">Usual pickup</th>
                <th className="px-4 py-2.5 font-semibold">Vehicle</th>
                <th className="px-4 py-2.5 font-semibold">Consented</th>
                <th className="px-4 py-2.5" />
              </tr>
            </thead>
            <tbody>
              {rows.rows.map((r) => (
                <tr key={r.phone_key} className="border-b border-ink-800/60 last:border-0">
                  <td className="whitespace-nowrap px-4 py-2.5 tabular-nums text-bone-200">{r.phone_masked}</td>
                  <td className="px-4 py-2.5 text-bone-300">{r.customer_name || "—"}</td>
                  <td className="px-4 py-2.5 text-bone-400">{r.usual_pickup || "—"}</td>
                  <td className="px-4 py-2.5 text-bone-400">{r.preferred_vehicle || "—"}</td>
                  <td className="whitespace-nowrap px-4 py-2.5 text-xs text-bone-500">{r.consent_at.slice(0, 10)}</td>
                  <td className="px-4 py-2.5 text-right">
                    <button
                      type="button"
                      onClick={() => remove(r)}
                      disabled={busy}
                      className="btn-ghost !border-rose-500/40 !px-3 !py-1.5 !text-xs !text-rose-300 hover:!bg-rose-500/10"
                    >
                      Delete
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}


export default function AdminPage() {
  const [passcode, setPasscode] = useState(() => localStorage.getItem(PASSCODE_KEY) || "");
  const [verified, setVerified] = useState(false);
  const [booting, setBooting] = useState(() => Boolean(localStorage.getItem(PASSCODE_KEY)));
  const [tab, setTab] = useState("all");
  const [stats, setStats] = useState(null);
  const [bookings, setBookings] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");

  const load = useCallback(async (code, status) => {
    setLoading(true);
    setError("");
    try {
      const [s, b] = await Promise.all([api.adminStats(code), api.adminBookings(code, status)]);
      setStats(s);
      setBookings(b.bookings);
      setVerified(true);
      localStorage.setItem(PASSCODE_KEY, code);
    } catch (err) {
      if (err.status === 401) {
        localStorage.removeItem(PASSCODE_KEY);
        setVerified(false);
        setError("Your passcode is no longer valid.");
      } else {
        setError(err.message);
      }
    } finally {
      setLoading(false);
      setBooting(false);
    }
  }, []);

  // Auto-unlock with a stored passcode on first mount.
  useEffect(() => {
    if (passcode) load(passcode, "all");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Reload whenever the status tab changes, once unlocked.
  useEffect(() => {
    if (verified && passcode) load(passcode, tab);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab]);

  const refresh = () => passcode && load(passcode, tab);

  const onUpdated = (updated) => {
    setBookings((list) => list.map((b) => (b.id === updated.id ? updated : b)));
    if (passcode) api.adminStats(passcode).then(setStats).catch(() => {});
  };

  const onAuthError = () => {
    localStorage.removeItem(PASSCODE_KEY);
    setVerified(false);
    setError("Your passcode is no longer valid.");
  };

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return bookings;
    return bookings.filter((b) =>
      [b.reference, b.customer_name, b.customer_phone, b.customer_email, b.pickup_location, b.driver_name || ""]
        .join(" ")
        .toLowerCase()
        .includes(q)
    );
  }, [bookings, query]);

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
        title="Dispatch board"
        initialError={error}
        onUnlock={(code) => {
          setError("");
          setPasscode(code);
          load(code, tab);
        }}
      />
    );
  }

  return (
    <div className="mx-auto max-w-6xl px-5 py-10 sm:px-8">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="eyebrow">Operator</p>
          <h1 className="display mt-1.5 text-3xl font-semibold text-bone-50">Dispatch board</h1>
          <p className="mt-1 text-sm text-bone-500">
            {stats
              ? `${stats.pending} awaiting confirmation · ${stats.confirmed} confirmed · ${stats.in_progress} on the road`
              : "Loading…"}
          </p>
        </div>
        <button type="button" onClick={refresh} disabled={loading} className="btn-ghost !py-2">
          {loading ? <Spinner className="h-4 w-4" /> : <RefreshIcon className="h-4 w-4" />}
          Refresh
        </button>
      </div>

      {error && <div className="mt-4"><Notice kind="error">{error}</Notice></div>}

      <div className="mt-6 grid grid-cols-2 gap-3 lg:grid-cols-4">
        <StatTile label="Pending" value={stats?.pending ?? "—"} hint="Awaiting confirmation" accent="text-[#fab219]" />
        <StatTile label="Confirmed" value={stats?.confirmed ?? "—"} hint="Ready to dispatch" />
        <StatTile label="On the road" value={stats?.in_progress ?? "—"} hint="Currently in progress" />
        <StatTile
          label="Booked today"
          value={stats ? money(stats.revenue_today_cents, stats.currency) : "—"}
          hint={stats ? `${stats.trips_today} pickup${stats.trips_today === 1 ? "" : "s"} scheduled` : undefined}
          accent="text-gold-300"
        />
      </div>

      <div className="mt-7 flex flex-wrap items-center gap-3">
        <div className="no-scrollbar flex flex-1 gap-1 overflow-x-auto rounded-xl border border-ink-700 bg-ink-900/60 p-1">
          {TABS.map((t) => (
            <button
              key={t}
              type="button"
              onClick={() => setTab(t)}
              className={`whitespace-nowrap rounded-lg px-3.5 py-1.5 text-xs font-medium transition ${
                tab === t ? "bg-ink-700 text-bone-50" : "text-bone-400 hover:text-bone-200"
              }`}
            >
              {t === "all" ? "All" : statusMeta(t).label}
            </button>
          ))}
        </div>
        <div className="relative w-full sm:w-64">
          <SearchIcon className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-bone-500" />
          <input
            aria-label="Search bookings"
            className="field !pl-9 !py-2 !text-xs"
            placeholder="Search reference, name, phone…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>
      </div>

      <ul className="mt-4 grid gap-3 lg:grid-cols-2">
        {filtered.map((b) => (
          <BookingRow
            key={b.id}
            booking={b}
            passcode={passcode}
            onUpdated={onUpdated}
            onAuthError={onAuthError}
          />
        ))}
      </ul>

      {!loading && filtered.length === 0 && (
        <div className="card mt-4">
          <EmptyState
            title={query ? "No bookings match that search" : "No bookings in this view"}
            icon={query ? <SearchIcon className="h-6 w-6" /> : <ClockIcon className="h-6 w-6" />}
          >
            {query ? "Try a different reference or name." : "New requests will appear here as they come in."}
          </EmptyState>
        </div>
      )}

      <MemoryPanel passcode={passcode} onAuthError={onAuthError} />
    </div>
  );
}