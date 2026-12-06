import { useEffect, useState } from "react";
import { api } from "../lib/api.js";
import { formatDateTime } from "../lib/format.js";
import { serviceLabel } from "../lib/labels.js";
import { Notice, Spinner } from "../components/ui.jsx";
import { CheckIcon } from "../components/Icons.jsx";

// The public acknowledgement page. One booking, one role, no account.
//
// The token in the URL is the credential; the API decides what to show and refuses an
// expired one, so this page never makes a policy decision of its own — it renders the
// answer and offers the action the answer says is available (`can_arrive`).

function tokenFromPath() {
  const match = window.location.pathname.match(/^\/ack\/([^/]+)\/?$/);
  // (the "#details" part of a reminder link is a hash, so it never reaches the path)
  return match ? decodeURIComponent(match[1]) : "";
}

// 1 to 5 stars and a message, after the trip (2 Dec 2026). Shown once the trip has started,
// to both the passenger and the driver; a second submission keeps the first.
function RatingForm({ token, view, onRated }) {
  const [stars, setStars] = useState(0);
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  if (view.rated_at) {
    return (
      <p className="flex items-center gap-2 text-sm text-emerald-300">
        <CheckIcon className="h-4 w-4" />
        Thank you for your rating ({view.rating}/5).
      </p>
    );
  }
  if (!view.can_rate) return null;

  const submit = async (e) => {
    e.preventDefault();
    if (!stars) {
      setError("Please choose 1 to 5 stars.");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const r = await api.ackSubmit(token, { action: "rate", rating: stars, feedback: comment.trim() || undefined });
      onRated(stars, r.rated_at);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} className="space-y-3">
      <p className="label">{view.role === "driver" ? "How did this trip go?" : "How was your trip?"}</p>
      <div className="flex gap-1" role="radiogroup" aria-label="Rating, 1 to 5 stars">
        {[1, 2, 3, 4, 5].map((n) => (
          <button
            key={n}
            type="button"
            role="radio"
            aria-checked={stars === n}
            aria-label={`${n} star${n > 1 ? "s" : ""}`}
            onClick={() => setStars(n)}
            className={`text-3xl leading-none ${n <= stars ? "text-gold-300" : "text-bone-600"}`}
          >
            ★
          </button>
        ))}
      </div>
      <textarea
        rows={3}
        maxLength={1000}
        className="field"
        placeholder="Tell us more (optional)"
        value={comment}
        onChange={(e) => setComment(e.target.value)}
      />
      <button type="submit" disabled={busy} className="btn-gold w-full">
        {busy ? <Spinner className="h-4 w-4" /> : "Send rating"}
      </button>
      {error && <Notice kind="error">{error}</Notice>}
    </form>
  );
}

// "Update my details": the person's own contact details only (never the trip: a new time or
// address changes the fare, so that still goes through the office). Reached from the
// "#details" link in every reminder.
const DETAIL_FIELDS = {
  passenger: [
    ["name", "Name"], ["phone", "Mobile (with country code)"], ["email", "Email"],
    ["wechat_id", "WeChat ID"], ["flight_number", "Flight number"], ["pickup_note", "Note for the driver"],
  ],
  driver: [["name", "Name"], ["phone", "Mobile (with country code)"], ["email", "Email"], ["car_plate", "Car plate"]],
};

function DetailsForm({ token, role }) {
  const [values, setValues] = useState(null);
  const [state, setState] = useState("idle"); // idle | saving | saved | closed
  const [error, setError] = useState("");

  useEffect(() => {
    api
      .ackDetails(token)
      .then((r) => setValues(Object.fromEntries(Object.entries(r.details).map(([k, v]) => [k, v ?? ""]))))
      .catch((e) => (e.status === 410 ? setState("closed") : setError(e.message)));
  }, [token]);

  useEffect(() => {
    if (values && window.location.hash === "#details") {
      document.getElementById("details")?.scrollIntoView({ behavior: "smooth" });
    }
  }, [values]);

  if (state === "closed") return null;
  if (!values) return error ? <Notice kind="error">{error}</Notice> : null;

  const save = async (e) => {
    e.preventDefault();
    setState("saving");
    setError("");
    try {
      const r = await api.ackSaveDetails(token, values);
      setValues(Object.fromEntries(Object.entries(r.details).map(([k, v]) => [k, v ?? ""])));
      setState("saved");
    } catch (err) {
      setError(err.message);
      setState("idle");
    }
  };

  return (
    <form id="details" onSubmit={save} className="space-y-3">
      <p className="label">Update my details</p>
      {DETAIL_FIELDS[role].map(([key, label]) => (
        <div key={key}>
          <label htmlFor={`d-${key}`} className="text-xs text-bone-500">{label}</label>
          <input
            id={`d-${key}`}
            className="field"
            value={values[key] ?? ""}
            onChange={(e) => {
              setValues({ ...values, [key]: e.target.value });
              setState("idle");
            }}
          />
        </div>
      ))}
      <button type="submit" disabled={state === "saving"} className="btn-ghost w-full">
        {state === "saving" ? <Spinner className="h-4 w-4" /> : "Save my details"}
      </button>
      {state === "saved" && <p className="text-xs text-emerald-300">Saved. The office and your driver see the new details.</p>}
      {error && <Notice kind="error">{error}</Notice>}
      <p className="text-xs text-bone-500">To change the time or the address, please WhatsApp us.</p>
    </form>
  );
}

// "Something is wrong" (2 Dec 2026), as in the Power Automate response flows. One quiet link
// that opens a short form; sending it alerts the office at once (a RED case and an email).
const RESPONSES = {
  cancel: { label: "I no longer need this trip", ask: "Tell us why (optional)", send: "Ask the office to cancel" },
  unable: { label: "I can't do this job", ask: "What happened? (optional)", send: "Tell the office now" },
  help: { label: "I can't find my driver", ask: "Where are you exactly? (optional)", send: "Alert the office" },
  issue: { label: "Report a problem", ask: "What is the problem?", send: "Alert the office" },
};
const DONE_TEXT = {
  cancel: "You asked not to proceed",
  unable: "You told us you can't do this job",
  help: "You told us you can't find your driver",
  issue: "You reported a problem",
};

function ResponseBox({ token, view, action, onDone }) {
  const [open, setOpen] = useState(false);
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const r = RESPONSES[action];

  if (message || view.response === action) {
    return (
      <div className="mt-3 rounded-lg border border-amber-500/40 bg-amber-500/10 p-3 text-sm text-amber-100">
        <p className="font-semibold">{DONE_TEXT[action]}.</p>
        <p className="mt-1">{message || "The office has been alerted and will contact you."}</p>
      </div>
    );
  }
  if (!open) {
    return (
      <button type="button" onClick={() => setOpen(true)} className="mt-3 text-sm text-bone-400 underline">
        {r.label}
      </button>
    );
  }
  const send = async () => {
    setBusy(true);
    setError("");
    try {
      const result = await api.ackSubmit(token, { action, feedback: note.trim() || undefined });
      setMessage(result.message || "The office has been alerted.");
      onDone(action, result.responded_at);
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="mt-3 space-y-2">
      <label className="label">{r.ask}</label>
      <textarea rows={2} maxLength={1000} className="field" value={note} onChange={(e) => setNote(e.target.value)} />
      <div className="flex gap-2">
        <button type="button" onClick={send} disabled={busy}
          className="btn-ghost flex-1 !border-red-500/50 !bg-red-500/10 !text-red-200">
          {busy ? <Spinner className="h-4 w-4" /> : r.send}
        </button>
        <button type="button" onClick={() => setOpen(false)} className="btn-ghost">Back</button>
      </div>
      {error && <Notice kind="error">{error}</Notice>}
    </div>
  );
}

// "Need help with this trip?" (6 Dec 2026): any message, any time the link is open, plus a
// red urgent button. Each message becomes a case; the urgent one also emails the office.
function HelpBox({ token, isDriver }) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [sent, setSent] = useState(null);

  const send = async (urgent) => {
    if (!urgent && text.trim().length < 2) {
      setError("Please type your message.");
      return;
    }
    setBusy(urgent ? "urgent" : "message");
    setError("");
    try {
      const result = await api.ackMessage(token, { text: text.trim(), urgent });
      setSent(result);
      setText("");
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy("");
    }
  };

  return (
    <div className="mt-6 border-t border-ink-700/60 pt-5">
      <p className="text-sm font-semibold text-bone-100">Need help with this trip?</p>
      <button
        type="button"
        onClick={() => send(true)}
        disabled={Boolean(busy)}
        className="mt-3 w-full rounded-xl bg-red-600 px-4 py-3.5 text-base font-bold text-white shadow-lg shadow-red-900/40 hover:bg-red-500 disabled:opacity-60"
      >
        {busy === "urgent" ? <Spinner className="h-4 w-4" /> : isDriver ? "🚨 Urgent: I need the office now" : "🚨 Urgent: my driver isn't here"}
      </button>
      <p className="mt-1.5 text-xs text-bone-500">Alerts our team straight away. Add details below if you can.</p>
      <label htmlFor="helptext" className="label mt-4">Or send us a message</label>
      <textarea
        id="helptext"
        rows={3}
        maxLength={1000}
        className="field"
        placeholder={isDriver ? "Running late, problem at the pickup…" : "Change the time, add a stop, lost item, feedback…"}
        value={text}
        onChange={(e) => setText(e.target.value)}
      />
      <button type="button" onClick={() => send(false)} disabled={Boolean(busy)} className="btn-ghost mt-2 w-full">
        {busy === "message" ? <Spinner className="h-4 w-4" /> : "Send message"}
      </button>
      {sent && (
        <div className={`mt-3 rounded-lg p-3 text-sm ${sent.urgent ? "border border-red-500/40 bg-red-500/10 text-red-100" : "border border-emerald-500/40 bg-emerald-500/10 text-emerald-100"}`}>
          {sent.message}
        </div>
      )}
      {error && <div className="mt-2"><Notice kind="error">{error}</Notice></div>}
    </div>
  );
}

function Summary({ view }) {
  return (
    <dl className="mt-5 grid gap-2 text-sm sm:grid-cols-2">
      <div>
        <dt className="text-xs uppercase tracking-wide text-bone-500">Booking</dt>
        <dd className="text-gold-300">{view.reference}</dd>
      </div>
      <div>
        <dt className="text-xs uppercase tracking-wide text-bone-500">Pickup</dt>
        <dd className="text-bone-100">{formatDateTime(view.pickup_at)}</dd>
      </div>
      <div className="sm:col-span-2">
        <dt className="text-xs uppercase tracking-wide text-bone-500">From</dt>
        <dd className="text-bone-100">{view.pickup_location}</dd>
      </div>
      {view.dropoff_location && (
        <div className="sm:col-span-2">
          <dt className="text-xs uppercase tracking-wide text-bone-500">To</dt>
          <dd className="text-bone-200">{view.dropoff_location}</dd>
        </div>
      )}
      <div>
        <dt className="text-xs uppercase tracking-wide text-bone-500">Service</dt>
        <dd className="text-bone-200">
          {view.vehicle_name} · {serviceLabel(view.service_type)}
        </dd>
      </div>
      {view.driver_name && (
        <div>
          <dt className="text-xs uppercase tracking-wide text-bone-500">Chauffeur</dt>
          <dd className="text-bone-100">{view.driver_name}</dd>
        </div>
      )}
      {view.flight_number && (
        <div>
          <dt className="text-xs uppercase tracking-wide text-bone-500">Flight</dt>
          <dd className="text-bone-200">{view.flight_number}</dd>
        </div>
      )}
    </dl>
  );
}

export default function AckPage() {
  const [token] = useState(tokenFromPath);
  const [view, setView] = useState(null);
  const [state, setState] = useState("loading"); // loading | ready | expired | missing | error
  const [error, setError] = useState("");
  const [feedback, setFeedback] = useState("");
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(null); // the AckResult just returned
  const [arriveBusy, setArriveBusy] = useState(false);
  const [arriveError, setArriveError] = useState("");

  useEffect(() => {
    if (!token) {
      setState("missing");
      return;
    }
    let alive = true;
    api
      .ackGet(token)
      .then((v) => alive && (setView(v), setState(v.expired ? "expired" : "ready")))
      .catch((e) => {
        if (!alive) return;
        if (e.status === 410) {
          // 410 is both "expired" and "reassigned"; the server's message says which.
          setState(String(e.message || "").includes("reassigned") ? "reassigned" : "expired");
        }
        else if (e.status === 404) setState("missing");
        else {
          setError(e.message);
          setState("error");
        }
      });
    return () => {
      alive = false;
    };
  }, [token]);

  const acknowledge = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const result = await api.ackSubmit(token, { action: "acknowledge", feedback: feedback.trim() || undefined });
      setDone(result);
      setView((v) => (v ? { ...v, acknowledged_at: result.acknowledged_at } : v));
    } catch (err) {
      if (err.status === 410) {
        setState(String(err.message || "").includes("reassigned") ? "reassigned" : "expired");
      } else setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  const confirmArrival = async () => {
    setArriveBusy(true);
    setArriveError("");
    try {
      const result = await api.ackSubmit(token, { action: "arrive" });
      setView((v) => (v ? { ...v, arrived_at: result.arrived_at, can_arrive: false } : v));
    } catch (err) {
      if (err.status === 410) setState("expired");
      else if (err.status === 409) setArriveError(err.message);
      else setArriveError(err.message);
    } finally {
      setArriveBusy(false);
    }
  };

  if (state === "loading") {
    return (
      <div className="flex justify-center py-32">
        <Spinner className="h-7 w-7 text-gold-400" />
      </div>
    );
  }

  if (state === "reassigned") {
    return (
      <div className="mx-auto max-w-lg px-5 py-20">
        <div className="card p-7 text-center">
          <h1 className="display text-2xl font-semibold text-bone-50">
            This trip has been reassigned
          </h1>
          <p className="mt-2 text-sm text-bone-500">
            You are no longer the driver on this booking, so this link no longer works.
            The office will send the new driver their own link. If you think this is a
            mistake, please contact us.
          </p>
        </div>
      </div>
    );
  }

  if (state === "missing" || state === "expired" || state === "error") {
    return (
      <div className="mx-auto max-w-lg px-5 py-20">
        <div className="card p-7 text-center">
          <h1 className="display text-2xl font-semibold text-bone-50">
            {state === "expired" ? "This link has expired" : state === "missing" ? "This link is not valid" : "Something went wrong"}
          </h1>
          <p className="mt-2 text-sm text-bone-500">
            {state === "expired"
              ? "Acknowledgement closes two hours after pickup. Please contact us if you still need to confirm this trip."
              : state === "missing"
              ? "The link may be incomplete. Please use the link exactly as it was sent to you."
              : error}
          </p>
        </div>
      </div>
    );
  }

  const roleLabel = view.role === "driver" ? "Driver acknowledgement" : "Passenger acknowledgement";
  const isDriver = view.role === "driver";
  const acknowledged = Boolean(view.acknowledged_at);
  const arrived = Boolean(view.arrived_at);
  const closed = Boolean(view.ack_closed);

  return (
    <div className="mx-auto max-w-lg px-5 py-12">
      <p className="eyebrow">{roleLabel}</p>
      <h1 className="display mt-2 text-3xl font-semibold text-bone-50">
        {closed ? "Thank you for travelling with us" : acknowledged ? "Thank you — acknowledged" : "Please confirm this trip"}
      </h1>
      <p className="mt-1.5 text-sm text-bone-500">
        {closed
          ? "Please rate the trip below."
          : acknowledged
          ? // The form is behind them; don't ask again. Only the arrival action, if any,
            // is still open.
            !arrived && view.can_arrive
            ? "Our team has your confirmation. Let us know when you reach the pickup point."
            : "Our team has your confirmation. You can close this page."
          : isDriver
          ? "Confirm you have this pickup. When you reach the pickup point, press \"I've arrived\"."
          : "Confirm this pickup so our team knows you've seen the details. When you reach the pickup point, press \"I've arrived\"."}
      </p>

      <div className="card mt-6 p-6">
        <Summary view={view} />

        <HelpBox token={token} isDriver={isDriver} />

        {!closed && (
        <div className="mt-6 border-t border-ink-700/60 pt-5">
          {acknowledged ? (
            <p className="flex items-center gap-2 text-sm text-emerald-300">
              <CheckIcon className="h-4 w-4" />
              Acknowledged {formatDateTime(view.acknowledged_at)}.
            </p>
          ) : (
            <form onSubmit={acknowledge} className="space-y-3">
              <label htmlFor="feedback" className="label">
                Anything we should know? <span className="font-normal text-bone-500">(optional)</span>
              </label>
              <textarea
                id="feedback"
                rows={3}
                maxLength={1000}
                className="field"
                placeholder="Flight delayed, different terminal, running late…"
                value={feedback}
                onChange={(e) => setFeedback(e.target.value)}
              />
              <button type="submit" disabled={busy} className="btn-gold w-full">
                {busy ? <Spinner className="h-4 w-4" /> : "I acknowledge"}
              </button>
              {error && <Notice kind="error">{error}</Notice>}
            </form>
          )}
          <ResponseBox
            token={token}
            view={view}
            action={isDriver ? "unable" : "cancel"}
            onDone={(response, responded_at) => setView((v) => ({ ...v, response, responded_at }))}
          />
        </div>
        )}

        {!closed && (
          <div className="mt-5 border-t border-ink-700/60 pt-5">
            {arrived ? (
              <p className="flex items-center gap-2 text-sm text-emerald-300">
                <CheckIcon className="h-4 w-4" />
                Arrival confirmed {formatDateTime(view.arrived_at)}.
              </p>
            ) : view.can_arrive ? (
              <>
                <button
                  type="button"
                  onClick={confirmArrival}
                  disabled={arriveBusy}
                  className="btn-ghost w-full !border-emerald-500/40 !bg-emerald-500/10 !text-emerald-200"
                >
                  {arriveBusy ? <Spinner className="h-4 w-4" /> : "I've arrived at the pickup point"}
                </button>
                {arriveError && <div className="mt-2"><Notice kind="error">{arriveError}</Notice></div>}
              </>
            ) : (
              <p className="text-xs text-bone-500">
                The "I've arrived" button opens 30 minutes before pickup.
              </p>
            )}
            {(view.can_arrive || arrived) && (
              <ResponseBox
                token={token}
                view={view}
                action={isDriver ? "issue" : "help"}
                onDone={(response, responded_at) => setView((v) => ({ ...v, response, responded_at }))}
              />
            )}
          </div>
        )}

        {(view.can_rate || view.rated_at) && (
          <div className="mt-5 border-t border-ink-700/60 pt-5">
            <RatingForm
              token={token}
              view={view}
              onRated={(rating, rated_at) => setView((v) => ({ ...v, rating, rated_at, can_rate: false }))}
            />
          </div>
        )}

        {!closed && (
          <div className="mt-5 border-t border-ink-700/60 pt-5">
            <DetailsForm token={token} role={view.role} />
          </div>
        )}
      </div>

      {done && done.acknowledged_at && (
        <p className="mt-4 text-xs text-bone-500">
          Your details were recorded. You can close this page.
        </p>
      )}
    </div>
  );
}