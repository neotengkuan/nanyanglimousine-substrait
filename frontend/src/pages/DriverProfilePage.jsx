import { useEffect, useState } from "react";
import { api } from "../lib/api.js";
import { Notice, Spinner } from "../components/ui.jsx";
import { DriverPrefsForm } from "../components/DriverPrefsForm.jsx";

// A driver's own profile (4 Dec 2026), from the private link in every job offer.

export default function DriverProfilePage() {
  const token = decodeURIComponent((window.location.pathname.match(/^\/driver\/([^/]+)/) || [])[1] || "");
  const [d, setD] = useState(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    api.driverGet(token).then(setD).catch((e) => setError(e.message));
  }, [token]);

  const save = async (payload) => {
    setBusy(true);
    setError("");
    setSaved(false);
    try {
      setD(await api.driverSave(token, payload));
      setSaved(true);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  if (!d && !error) {
    return (
      <div className="flex justify-center py-24">
        <Spinner className="h-6 w-6 text-gold-400" />
      </div>
    );
  }
  return (
    <div className="mx-auto max-w-xl px-5 py-8">
      <p className="eyebrow">Driver profile</p>
      <h1 className="display mt-1 text-2xl font-semibold text-bone-50">{d ? d.name : "Driver profile"}</h1>
      <p className="mt-2 text-sm text-bone-500">
        Your answers decide which jobs are offered to you. You can change them at any time.
      </p>
      {error && <Notice kind="error">{error}</Notice>}
      {saved && <Notice kind="info">Saved. Thank you.</Notice>}
      {d && (
        <div className="card mt-5 px-5 py-5">
          <DriverPrefsForm key={d.updated_at || "x"} driver={d} busy={busy} onSave={save} saveLabel="Save my answers" />
        </div>
      )}
    </div>
  );
}
