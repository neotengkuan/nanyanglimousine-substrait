import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../lib/api.js";
import { PASSCODE_KEY, PasscodeGate } from "../components/PasscodeGate.jsx";
import { Notice, Spinner, EmptyState } from "../components/ui.jsx";
import { RefreshIcon } from "../components/Icons.jsx";
import {
  CASE_STATUS_META,
  MANUAL_ORIGINS,
  lightMeta,
  originLabel,
  whenLabel,
  caseContext,
  contactLabel,
  bookingStatusLabel,
  jevNumbers,
} from "../lib/cases.js";

const CHECK_INTERVAL_MS = 5 * 60 * 1000;

const TABS = [
  { key: "open", label: "Open" },
  { key: "all", label: "All" },
  { key: "new", label: "New" },
  { key: "in_progress", label: "In progress" },
  { key: "resolved", label: "Resolved" },
];

function LightPill({ light }) {
  const meta = lightMeta(light);
  return (
    <span className={`pill ${meta.className}`}>
      <span className="h-1.5 w-1.5 rounded-full" style={{ backgroundColor: meta.dot }} />
      {meta.label}
    </span>
  );
}

function StatusSelect({ value, onChange, disabled }) {
  return (
    <label className="flex items-center gap-1.5 text-xs text-bone-500">
      Status
      <select
        className="field !w-auto !px-2 !py-1 !text-xs"
        value={value}
        disabled={disabled}
        onChange={(e) => onChange(e.target.value)}
      >
        {Object.entries(CASE_STATUS_META).map(([key, meta]) => (
          <option key={key} value={key}>
            {meta.label}
          </option>
        ))}
      </select>
    </label>
  );
}

// Opens WhatsApp with the message already typed; staff press Send. Nothing is sent by
// this app. The link is prepared by the server (reference, pickup, place, driver's ack
// link), so the browser only opens it.
// The triage crew's draft reply to a booking-page message (6 Dec 2026): staff read it,
// then send it by WhatsApp (message typed in, press Send) or copy it into an email.
function DraftReply({ item }) {
  const [copied, setCopied] = useState(false);
  if (item.draft_state === "pending") {
    return <p className="mt-3 text-xs text-bone-400">Triage crew is drafting a reply… refresh in a minute.</p>;
  }
  if (item.draft_state !== "ready") {
    return (
      <p className="mt-3 text-xs text-amber-300">
        No draft reply: {item.draft_note || "left to staff"}. Please reply yourself.
      </p>
    );
  }
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(item.draft_reply);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };
  return (
    <div className="mt-3 rounded-lg border border-gold-500/30 bg-gold-500/5 p-3">
      <p className="text-xs font-semibold uppercase tracking-wide text-gold-300">Draft reply · checked by the triage crew</p>
      <p className="mt-1.5 whitespace-pre-wrap break-words text-sm text-bone-100">{item.draft_reply}</p>
      <div className="mt-2 flex flex-wrap gap-2">
        {item.draft_whatsapp && (
          <a href={item.draft_whatsapp} target="_blank" rel="noreferrer" className="btn-ghost !py-1.5 text-xs">
            WhatsApp this reply
          </a>
        )}
        <button type="button" onClick={copy} className="btn-ghost !py-1.5 text-xs">
          {copied ? "Copied" : "Copy for email"}
        </button>
      </div>
    </div>
  );
}

function WhatsAppButton({ item, passcode, role = "driver", onAuthError }) {
  const [state, setState] = useState("idle"); // idle | loading | ready | unavailable
  const [link, setLink] = useState(null);
  const [problem, setProblem] = useState("");
  const label = role === "driver" ? "WhatsApp driver" : "WhatsApp passenger";

  const load = async () => {
    if (state === "loading" || state === "ready") return;
    setState("loading");
    try {
      // Each role is resolved separately, so each person is sent their own link.
      const result = await api.adminCaseWhatsApp(passcode, item.id, role);
      setLink(result.link);
      setProblem(result.problem || "");
      setState(result.link ? "ready" : "unavailable");
    } catch (e) {
      if (e.status === 401) onAuthError();
      setProblem(e.message);
      setState("unavailable");
    }
  };

  if (state === "ready" && link) {
    return (
      <a
        href={link}
        target="_blank"
        rel="noopener noreferrer"
        className="btn-ghost !px-3 !py-1.5 !text-xs !border-emerald-500/40 !bg-emerald-500/10 !text-emerald-200"
      >
        {label}
      </a>
    );
  }

  return (
    <span className="inline-flex flex-col">
      <button
        type="button"
        onClick={load}
        disabled={state === "loading"}
        className="btn-ghost !px-3 !py-1.5 !text-xs"
        title={problem || `Prepare a WhatsApp message for the ${role}`}
      >
        {state === "loading" ? <Spinner className="h-3 w-3" /> : label}
      </button>
      {state === "unavailable" && problem && (
        <span className="mt-1 text-[11px] text-bone-500">{problem}</span>
      )}
    </span>
  );
}

// Staff log a contact they took by WhatsApp, email or phone. The system origins (chat,
// ack, check) are not offered, and the server rejects them too — a hand-made case must
// stay distinguishable from a triaged one.
function NewCaseForm({ passcode, onCreated, onAuthError }) {
  const [open, setOpen] = useState(false);
  const [origin, setOrigin] = useState("whatsapp");
  const [contact, setContact] = useState("");
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    setNote("");
    try {
      const created = await api.adminCreateCase(passcode, {
        origin,
        contact: contact.trim(),
        message: message.trim(),
      });
      onCreated(created);
      setContact("");
      setMessage("");
      setNote(
        created.reason === "triage unavailable"
          ? "Saved, but triage was unavailable — it is queued as AMBER."
          : `Saved as ${created.light}.`
      );
    } catch (err) {
      if (err.status === 401) onAuthError();
      else setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mt-4 rounded-xl border border-ink-700 bg-ink-900/60">
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center justify-between px-4 py-3 text-left text-sm font-medium text-bone-200"
      >
        New case
        <span className="text-xs text-bone-500">{open ? "Hide" : "Log a contact"}</span>
      </button>
      {open && (
        <form onSubmit={submit} className="space-y-3 border-t border-ink-700/70 px-4 py-4">
          <div className="grid gap-3 sm:grid-cols-3">
            <div>
              <label htmlFor="nc-origin" className="label">Origin</label>
              <select id="nc-origin" className="field" value={origin} onChange={(e) => setOrigin(e.target.value)}>
                {MANUAL_ORIGINS.map((o) => (
                  <option key={o} value={o}>{originLabel(o)}</option>
                ))}
              </select>
            </div>
            <div className="sm:col-span-2">
              <label htmlFor="nc-contact" className="label">Contact</label>
              <input
                id="nc-contact"
                className="field"
                required
                maxLength={254}
                placeholder="Phone number, email or name"
                value={contact}
                onChange={(e) => setContact(e.target.value)}
              />
            </div>
          </div>
          <div>
            <label htmlFor="nc-message" className="label">Message</label>
            <textarea
              id="nc-message"
              rows={3}
              required
              maxLength={4000}
              className="field"
              placeholder="What did they say?"
              value={message}
              onChange={(e) => setMessage(e.target.value)}
            />
          </div>
          {error && <Notice kind="error">{error}</Notice>}
          {note && <Notice kind="success">{note}</Notice>}
          <button type="submit" disabled={busy || !contact.trim() || !message.trim()} className="btn-gold">
            {busy ? <Spinner className="h-4 w-4" /> : "Save case"}
          </button>
        </form>
      )}
    </div>
  );
}

function CaseRow({ item, passcode, onChanged, onAuthError }) {
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const change = async (status) => {
    if (status === item.status) return;
    setBusy(true);
    setErr("");
    try {
      const updated = await api.adminCaseStatus(passcode, item.id, status);
      onChanged(updated);
    } catch (e) {
      if (e.status === 401) onAuthError();
      else setErr(e.message);
    } finally {
      setBusy(false);
    }
  };

  const context = caseContext(item);

  return (
    <li className="card p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2">
          <LightPill light={item.light} />
          <span className="text-xs font-medium uppercase tracking-wide text-bone-500">
            {originLabel(item.origin)}
          </span>
          {context && <span className="text-xs text-gold-300">{context}</span>}
          {bookingStatusLabel(item) && (
            <span className="pill border-ink-600 bg-ink-800/60 text-bone-300">
              Booking {bookingStatusLabel(item)}
            </span>
          )}
        </div>
        <div className="text-right text-xs text-bone-500">
          <p>{whenLabel(item.created_at)}</p>
          {item.updated_at !== item.created_at && <p>updated {whenLabel(item.updated_at)}</p>}
        </div>
      </div>

      <p className="mt-2 whitespace-pre-wrap break-words text-sm text-bone-100">{item.message}</p>

      <p className={`mt-1.5 text-xs ${item.contact ? "text-bone-400" : "text-amber-300"}`}>
        {contactLabel(item)}
      </p>

      <p className="mt-2 text-xs text-bone-400">
        <span className="text-bone-500">Reason: </span>
        {item.reason}
      </p>
      <p className="mt-1 text-xs text-bone-500">
        Jev intent/urgency/mood/send_now:{" "}
        <span className="text-bone-400">
          {item.intent || "—"} · {jevNumbers(item)}
        </span>
      </p>
      {item.reminder_state === "failed" && (
        <p className="mt-1 text-xs text-rose-300" title={item.reminder_error || undefined}>
          Reminder email failed: {item.reminder_error || "unknown error"}
        </p>
      )}
      {item.reminder_state === "sent" && item.reminder_error && (
        <p className="mt-1 text-xs text-bone-500">{item.reminder_error}</p>
      )}
      {item.notify_state && item.notify_state !== "sent" && (
        <p className="mt-1 text-xs text-rose-300" title={item.notify_error || undefined}>
          {item.notify_state === "failed"
            ? `Owner email failed: ${item.notify_error || "unknown error"}`
            : "Owner email not configured"}
        </p>
      )}

      {item.draft_state && <DraftReply item={item} />}

      <div className="mt-3 flex flex-wrap items-center gap-3 border-t border-ink-700/60 pt-3">
        <StatusSelect value={item.status} onChange={change} disabled={busy} />
        {item.booking_reference && (
          <>
            <WhatsAppButton item={item} passcode={passcode} role="driver" onAuthError={onAuthError} />
            <WhatsAppButton item={item} passcode={passcode} role="passenger" onAuthError={onAuthError} />
          </>
        )}
        {item.status === "resolved" && item.resolved_at && (
          <span className="text-xs text-bone-500">resolved {whenLabel(item.resolved_at)}</span>
        )}
        {busy && <Spinner className="h-3 w-3 text-gold-400" />}
      </div>
      {err && <p className="mt-2 text-xs text-rose-300">{err}</p>}
    </li>
  );
}

// The scheduler's reminders (T-60 acknowledgement, T-15 arrival) also go on WhatsApp.
// Click mode: each item opens WhatsApp with the message typed in; staff press Send and the
// item is ticked off. Refreshes every minute so new reminders appear without a reload.
const WA_KIND = { offer: "job offer", received: "booking received (pending)", early: "booking confirmed (driver to follow)", confirm: "booking confirmation", ack: "acknowledgement", arrival: "arrival", feedback: "feedback (after the trip)" };

function WhatsAppDuePanel({ passcode, onAuthError }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState("");
  // The parent makes a new onAuthError on every render; a ref keeps it out of the
  // effect's dependencies so the panel does not refetch on every parent render.
  const authRef = useRef(onAuthError);
  authRef.current = onAuthError;

  const load = useCallback(async () => {
    try {
      setData(await api.adminWhatsAppDue(passcode));
      setError("");
    } catch (e) {
      if (e.status === 401) authRef.current();
      else setError(e.message);
    }
  }, [passcode]);

  useEffect(() => {
    load();
    const id = setInterval(load, 60000);
    return () => clearInterval(id);
  }, [load]);

  const markSent = async (item) => {
    try {
      const r = await api.adminWhatsAppSent(passcode, item.booking_id, item.kind, item.role, item.offer_id);
      setData((d) => ({
        ...d,
        items: d.items.map((x) => (x === item ? { ...x, sent_at: r.sent_at || "now" } : x)),
      }));
    } catch (e) {
      if (e.status === 401) authRef.current();
    }
  };

  const items = data?.items ?? [];
  return (
    <div className="mt-6 rounded-xl border border-emerald-500/30 bg-emerald-500/5 p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-base font-semibold text-bone-50">WhatsApp reminders due</h2>
        <span className="text-xs text-bone-500">
          {data?.mode === "business" ? "Sent automatically (WhatsApp Business)" : "Tap, then press Send in WhatsApp"}
        </span>
      </div>
      {error && <p className="mt-2 text-sm text-bone-500">{error}</p>}
      {data && items.length === 0 && (
        <p className="mt-2 text-sm text-bone-500">Nothing due. Confirmations appear once a booking is confirmed with a driver, reminders 60 and 15 minutes before pickup, and feedback 2 hours after.</p>
      )}
      <ul className="mt-3 space-y-2">
        {items.map((item) => (
          <li
            key={`${item.booking_id}-${item.kind}-${item.role}-${item.offer_id ?? ""}`}
            className="flex flex-wrap items-center justify-between gap-2 text-sm"
          >
            <span className="text-bone-200">
              {item.reference} · {item.pickup_at.slice(11, 16)} · {item.driver_name || item.role} {WA_KIND[item.kind]}
            </span>
            {item.sent_at ? (
              <span className="text-xs text-emerald-300">Sent ✓</span>
            ) : item.link ? (
              <a
                href={item.link}
                target="_blank"
                rel="noopener noreferrer"
                onClick={() => markSent(item)}
                className="btn-ghost !px-3 !py-1.5 !text-xs !border-emerald-500/40 !bg-emerald-500/10 !text-emerald-200"
              >
                WhatsApp {item.role}
              </a>
            ) : (
              <span className="text-xs text-bone-500">{item.problem}</span>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

export default function CasesPage() {
  const [passcode, setPasscode] = useState(() => localStorage.getItem(PASSCODE_KEY) || "");
  const [verified, setVerified] = useState(false);
  const [booting, setBooting] = useState(() => Boolean(localStorage.getItem(PASSCODE_KEY)));
  const [tab, setTab] = useState("open");
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [checking, setChecking] = useState(false);
  const [checkNote, setCheckNote] = useState("");

  const load = useCallback(
    async (code, which) => {
      setLoading(true);
      setError("");
      try {
        const d = await api.adminCases(code, which);
        setData(d);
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
    },
    []
  );

  // Auto-unlock with the stored passcode on first mount (the dispatch board's habit).
  useEffect(() => {
    if (passcode) load(passcode, "open");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (verified && passcode) load(passcode, tab);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab]);

  // Substrait has no scheduler, so this is the closest honest stand-in: while the page is
  // open, run the check every 5 minutes. Closed tab, no check — the caveat is on the page.
  useEffect(() => {
    if (!verified || !passcode) return undefined;
    const id = setInterval(() => {
      api.adminRunCheck(passcode).then(() => load(passcode, tab)).catch(onAuthError);
    }, CHECK_INTERVAL_MS);
    return () => clearInterval(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [verified, passcode, tab]);

  const onAuthError = () => {
    localStorage.removeItem(PASSCODE_KEY);
    setVerified(false);
    setError("Your passcode is no longer valid.");
  };

  const onChanged = (updated) => {
    setData((d) => (d ? { ...d, cases: d.cases.map((c) => (c.id === updated.id ? updated : c)) } : d));
  };

  const runCheck = async () => {
    setChecking(true);
    setCheckNote("");
    setError("");
    try {
      const r = await api.adminRunCheck(passcode);
      setCheckNote(
        [
          r.created === 0 ? "No new cases" : `${r.created} new case${r.created === 1 ? "" : "s"}`,
          r.reminded ? `${r.reminded} reminder${r.reminded === 1 ? "" : "s"} sent` : null,
          r.pruned ? `${r.pruned} old resolved case${r.pruned === 1 ? "" : "s"} removed` : null,
        ]
          .filter(Boolean)
          .join(" · ")
      );
      await load(passcode, tab);
      // We just ran it, so say so — after the reload, which carries the server's own
      // idea of the last run (a client clock is not the authority, but ours is at least
      // the run we caused).
      setData((d) => (d ? { ...d, last_check: r.ran_at } : d));
    } catch (e) {
      if (e.status === 401) onAuthError();
      else setError(e.message);
    } finally {
      setChecking(false);
    }
  };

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
        title="Case queue"
        initialError={error}
        onUnlock={(code) => {
          setError("");
          setPasscode(code);
          load(code, tab);
        }}
      />
    );
  }

  const items = data?.cases ?? [];
  const counts = items.reduce((acc, c) => ({ ...acc, [c.light]: (acc[c.light] || 0) + 1 }), {});

  return (
    <div className="mx-auto max-w-4xl px-5 py-10 sm:px-8">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="eyebrow">Operator</p>
          <h1 className="display mt-1.5 text-3xl font-semibold text-bone-50">Case queue</h1>
          <p className="mt-1 text-sm text-bone-500">
            Everything that needs a person, RED first.{" "}
            {items.length > 0 && (
              <span>
                {["RED", "AMBER", "GREEN"]
                  .filter((l) => counts[l])
                  .map((l) => `${counts[l]} ${l}`)
                  .join(" · ")}
              </span>
            )}
          </p>
        </div>
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={runCheck}
            disabled={checking}
            className="btn-ghost !py-2"
            title="Run the acknowledgement check and the 90-day retention now"
          >
            {checking ? <Spinner className="h-4 w-4" /> : <RefreshIcon className="h-4 w-4" />}
            Run check now
          </button>
          <button type="button" onClick={() => load(passcode, tab)} disabled={loading} className="btn-ghost !py-2">
            {loading ? <Spinner className="h-4 w-4" /> : <RefreshIcon className="h-4 w-4" />}
            Refresh
          </button>
        </div>
      </div>

      <WhatsAppDuePanel passcode={passcode} onAuthError={onAuthError} />

      {error && (
        <div className="mt-4">
          <Notice kind="error">{error}</Notice>
        </div>
      )}

      {data && data.triage_configured === false && (
        <div className="mt-4">
          <Notice kind="warn">
            Triage is not configured (TYPESAFE_API_KEY is unset). Chat messages are not being
            queued at all, and logged contacts are saved as AMBER “triage unavailable”.
          </Notice>
        </div>
      )}

      <NewCaseForm
        passcode={passcode}
        onCreated={() => {
          // Reload rather than prepend. Where a new case belongs depends on its light, and
          // that ordering is the server's promise: a GREEN case prepended locally would sit
          // above a RED one and quietly break the queue's only rule.
          load(passcode, tab);
        }}
        onAuthError={onAuthError}
      />

      <div className="no-scrollbar mt-6 flex gap-1 overflow-x-auto rounded-xl border border-ink-700 bg-ink-900/60 p-1">
        {TABS.map((t) => (
          <button
            key={t.key}
            type="button"
            onClick={() => setTab(t.key)}
            className={`whitespace-nowrap rounded-lg px-3.5 py-1.5 text-xs font-medium transition ${
              tab === t.key ? "bg-ink-700 text-bone-50" : "text-bone-400 hover:text-bone-200"
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>

      <ul className="mt-4 grid gap-3">
        {items.map((c) => (
          <CaseRow
            key={c.id}
            item={c}
            passcode={passcode}
            onChanged={onChanged}
            onAuthError={onAuthError}
          />
        ))}
      </ul>

      {!loading && items.length === 0 && (
        <div className="card mt-4">
          <EmptyState title="Nothing waiting">
            Cases appear here when a message, acknowledgement or check needs a person.
          </EmptyState>
        </div>
      )}

      {checkNote && <p className="mt-6 text-xs text-emerald-300">{checkNote}</p>}
      <p className="mt-6 text-xs text-bone-500">
        {data?.scheduler_configured === false ? (
          <span className="text-amber-300">Scheduler not configured (CHECK_TOKEN is unset) — nothing runs unless this page is open.</span>
        ) : data?.last_scheduler_run ? (
          `Scheduler last ran ${whenLabel(data.last_scheduler_run)}.`
        ) : (
          "The scheduler has not run yet."
        )}
      </p>
      <p className="mt-1 text-xs text-bone-500">
        {data?.last_check
          ? `This page's own check last ran ${whenLabel(data.last_check)}.`
          : "This page has not run a check yet this session."}{" "}
        {data?.scheduler_configured === false
          ? "This page also runs it every 5 minutes while open, and on Run check now. With no scheduler configured, nothing runs while the page is closed."
          : "This page also runs it every 5 minutes while open, and on Run check now; the scheduler covers the rest."}
      </p>
    </div>
  );
}