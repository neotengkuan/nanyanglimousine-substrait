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
  return match ? decodeURIComponent(match[1]) : "";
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

  return (
    <div className="mx-auto max-w-lg px-5 py-12">
      <p className="eyebrow">{roleLabel}</p>
      <h1 className="display mt-2 text-3xl font-semibold text-bone-50">
        {acknowledged ? "Thank you — acknowledged" : "Please confirm this trip"}
      </h1>
      <p className="mt-1.5 text-sm text-bone-500">
        {acknowledged
          ? // The form is behind them; don't ask again. Only the arrival action, if any,
            // is still open.
            isDriver && !arrived && view.can_arrive
            ? "Our team has your confirmation. Let us know when you reach the pickup point."
            : "Our team has your confirmation. You can close this page."
          : isDriver
          ? "Confirm you have this pickup. You can also tell us if you've arrived at the pickup point."
          : "Confirm this pickup so our team knows you've seen the details."}
      </p>

      <div className="card mt-6 p-6">
        <Summary view={view} />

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
        </div>

        {isDriver && (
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
                Arrival confirmation opens 30 minutes before pickup.
              </p>
            )}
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