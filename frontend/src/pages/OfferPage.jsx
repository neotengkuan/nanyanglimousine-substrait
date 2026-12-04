import { useEffect, useState } from "react";
import { api } from "../lib/api.js";
import { Notice, Spinner } from "../components/ui.jsx";

// A job offer (4 Dec 2026). The first driver to accept gets the job; the page then shows
// the outcome, and the usual confirmation and reminders follow by email and WhatsApp.

const OUTCOME = {
  accepted: ["The job is yours.", "You will get the booking confirmation with the passenger's details by email."],
  taken: ["Sorry, this job has already been taken.", "Another driver accepted it first. Thank you for replying."],
  declined: ["You declined this job.", "Thank you for letting us know."],
};

export default function OfferPage() {
  const token = decodeURIComponent((window.location.pathname.match(/^\/offer\/([^/]+)/) || [])[1] || "");
  const [o, setO] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api.offerGet(token).then(setO).catch((e) => setError(e.message));
  }, [token]);

  const answer = async (action) => {
    setBusy(true);
    setError("");
    try {
      setO(await api.offerAnswer(token, action));
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  if (!o && !error) {
    return (
      <div className="flex justify-center py-24">
        <Spinner className="h-6 w-6 text-gold-400" />
      </div>
    );
  }
  const outcome = o && OUTCOME[o.response];
  return (
    <div className="mx-auto max-w-xl px-5 py-8">
      <p className="eyebrow">Job offer</p>
      <h1 className="display mt-1 text-2xl font-semibold text-bone-50">{o ? o.reference : "Job offer"}</h1>
      {error && <Notice kind="error">{error}</Notice>}
      {o && (
        <>
          <pre className="card mt-4 whitespace-pre-wrap px-5 py-4 text-sm text-bone-200">{o.lines.join("\n")}</pre>
          {outcome ? (
            <div className="card mt-4 px-5 py-4">
              <p className="text-bone-50">{outcome[0]}</p>
              <p className="mt-1 text-sm text-bone-500">{outcome[1]}</p>
            </div>
          ) : (
            <div className="mt-5 flex gap-3">
              <button type="button" className="btn-gold" disabled={busy} onClick={() => answer("accept")}>
                Accept this job
              </button>
              <button type="button" className="btn-ghost" disabled={busy} onClick={() => answer("decline")}>
                Decline
              </button>
            </div>
          )}
          <p className="mt-6 text-sm text-bone-500">
            <a className="underline" href={`/driver/${encodeURIComponent(o.profile_token)}`}>
              Update your driver profile
            </a>{" "}
            (food, luggage, Meet &amp; Greet, children without a seat).
          </p>
        </>
      )}
    </div>
  );
}
