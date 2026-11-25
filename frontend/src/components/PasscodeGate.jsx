import { useState } from "react";
import { api } from "../lib/api.js";
import { LockIcon } from "./Icons.jsx";
import { Notice, Spinner } from "./ui.jsx";

// The one stored passcode for every staff page. Both the dispatch board and the case
// queue read it, so unlocking one unlocks the other — staff should not be asked twice.
export const PASSCODE_KEY = "nl_admin_passcode";

// Shared staff gate. Each page passes its own title because the two boards are
// different jobs, but the check, the message and the storage are the same.
export function PasscodeGate({ onUnlock, initialError = "", title = "Staff access", subtitle = "Staff access only." }) {
  const [code, setCode] = useState("");
  const [error, setError] = useState(initialError);
  const [busy, setBusy] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api.adminVerify(code);
      onUnlock(code);
    } catch (err) {
      // A 503 means the app has no ADMIN_PASSCODE set at all; any other failure here is a
      // wrong code (the endpoint only answers 204 or 401).
      setError(err.status === 503 ? err.message : "Incorrect passcode.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mx-auto max-w-sm px-5 py-20">
      <div className="card p-7">
        <div className="mx-auto flex h-11 w-11 items-center justify-center rounded-full border border-ink-700 bg-ink-950/60 text-gold-400">
          <LockIcon className="h-5 w-5" />
        </div>
        <h1 className="display mt-4 text-center text-2xl font-semibold text-bone-50">{title}</h1>
        <p className="mt-1 text-center text-sm text-bone-500">{subtitle}</p>
        <form onSubmit={submit} className="mt-6 space-y-3">
          <div>
            <label htmlFor="passcode" className="label">
              Passcode
            </label>
            <input
              id="passcode"
              type="password"
              autoFocus
              autoComplete="current-password"
              className="field"
              value={code}
              onChange={(e) => setCode(e.target.value)}
            />
          </div>
          {error && <Notice kind="error">{error}</Notice>}
          <button type="submit" disabled={busy || !code} className="btn-gold w-full">
            {busy ? <Spinner className="h-4 w-4" /> : "Unlock"}
          </button>
        </form>
      </div>
    </div>
  );
}