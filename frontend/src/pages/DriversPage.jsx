import { useCallback, useEffect, useState } from "react";
import { api } from "../lib/api.js";
import { PASSCODE_KEY, PasscodeGate } from "../components/PasscodeGate.jsx";
import { Notice, Spinner } from "../components/ui.jsx";
import { DriverPrefsForm } from "../components/DriverPrefsForm.jsx";

// The driver register (4 Dec 2026): who receives job offers, in what order, and each
// driver's own answers. Every change is also copied to Dataverse (DriverTable).

function DriverCard({ d, passcode, onSaved, onAuthError }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [copied, setCopied] = useState(false);

  const save = async (payload) => {
    setBusy(true);
    setError("");
    try {
      onSaved(await api.adminUpdateDriver(passcode, d.id, payload));
      setOpen(false);
    } catch (e) {
      if (e.status === 401) onAuthError();
      else setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  const copyLink = async () => {
    try {
      await navigator.clipboard.writeText(d.profile_link);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      /* clipboard refused: the link is shown below */
    }
  };

  return (
    <li className={`card px-5 py-4 ${d.active ? "" : "opacity-60"}`}>
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p className="text-bone-50">
          <span className="text-xs text-bone-500">#{d.priority_rank}</span> <strong>{d.name}</strong>
          {!d.active && <span className="ml-2 text-xs text-bone-500">(inactive)</span>}
          {d.stars !== undefined && (
            <span className="ml-3 text-sm text-gold-300" title="Last 100 passenger ratings; every driver starts with 100 five-star ratings">
              ★ {d.stars.toFixed(2)}
              <span className="ml-1 text-xs text-bone-500">
                ({d.ratings} rating{d.ratings === 1 ? "" : "s"})
              </span>
            </span>
          )}
          {d.accepts_everything && (
            <span className="ml-2 rounded-full bg-emerald-500/15 px-2 py-0.5 text-xs text-emerald-300">first batch</span>
          )}
        </p>
        <p className="text-xs text-bone-500">
          {d.phone || "no phone"} · {d.email || "no email"} {d.car_plate ? `· ${d.car_plate}` : ""}
        </p>
      </div>
      <p className="mt-1 text-xs text-bone-500">{d.summary.length ? d.summary.join(" · ") : "No answers yet"}</p>
      <div className="mt-2 flex flex-wrap gap-3 text-xs">
        <button type="button" className="text-gold-400 underline" onClick={() => setOpen((v) => !v)}>
          {open ? "Close" : "Edit"}
        </button>
        <button type="button" className="text-bone-300 underline" onClick={copyLink}>
          {copied ? "Copied" : "Copy the driver's own profile link"}
        </button>
        {d.updated_at && (
          <span className="text-bone-500">
            updated {d.updated_at.slice(0, 16).replace("T", " ")} by {d.updated_by}
          </span>
        )}
      </div>
      {error && <Notice kind="error">{error}</Notice>}
      {open && (
        <div className="mt-4">
          <DriverPrefsForm driver={d} staff busy={busy} onSave={save} />
        </div>
      )}
    </li>
  );
}

export default function DriversPage() {
  const [passcode, setPasscode] = useState(() => localStorage.getItem(PASSCODE_KEY) || "");
  const [verified, setVerified] = useState(false);
  const [booting, setBooting] = useState(() => Boolean(localStorage.getItem(PASSCODE_KEY)));
  const [list, setList] = useState([]);
  const [error, setError] = useState("");
  const [adding, setAdding] = useState(false);
  const [busy, setBusy] = useState(false);

  const onAuthError = () => {
    localStorage.removeItem(PASSCODE_KEY);
    setVerified(false);
    setError("Your passcode is no longer valid.");
  };

  const load = useCallback(async (code) => {
    setError("");
    try {
      setList(await api.adminDrivers(code));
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
        title="Drivers"
        initialError={error}
        onUnlock={(code) => {
          setPasscode(code);
          load(code);
        }}
      />
    );
  }

  const add = async (payload) => {
    setBusy(true);
    setError("");
    try {
      const d = await api.adminCreateDriver(passcode, payload);
      setList((l) => [...l, d].sort((a, b) => a.priority_rank - b.priority_rank));
      setAdding(false);
    } catch (e) {
      if (e.status === 401) onAuthError();
      else setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  const replace = (d) => setList((l) => l.map((x) => (x.id === d.id ? d : x)));

  return (
    <div className="mx-auto max-w-5xl px-5 py-8 sm:px-8">
      <p className="eyebrow">Job offers go out by priority rank</p>
      <h1 className="display mt-1 text-3xl font-semibold text-bone-50">Drivers</h1>
      <p className="mt-2 text-sm text-bone-500">
        {list.length} driver{list.length === 1 ? "" : "s"}. Each can update their own answers from the profile link in
        every job offer; changes are also copied to Dataverse.
      </p>
      {error && <Notice kind="error">{error}</Notice>}
      <div className="mt-4">
        {adding ? (
          <section className="card px-5 py-5">
            <h2 className="display text-lg font-semibold text-bone-50">Add a driver</h2>
            <div className="mt-3">
              <DriverPrefsForm staff busy={busy} onSave={add} saveLabel="Add driver" />
            </div>
          </section>
        ) : (
          <button type="button" className="btn-gold" onClick={() => setAdding(true)}>
            Add a driver
          </button>
        )}
      </div>
      <ul className="mt-6 space-y-3">
        {list.map((d) => (
          <DriverCard key={d.id} d={d} passcode={passcode} onSaved={replace} onAuthError={onAuthError} />
        ))}
      </ul>
    </div>
  );
}
