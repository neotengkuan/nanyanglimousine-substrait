import { useCallback, useEffect, useState } from "react";
import { api } from "../lib/api.js";
import { PASSCODE_KEY, PasscodeGate } from "../components/PasscodeGate.jsx";
import { Notice, Spinner, EmptyState } from "../components/ui.jsx";
import { RefreshIcon } from "../components/Icons.jsx";
import {
  CASE_STATUS_META,
  lightMeta,
  originLabel,
  whenLabel,
  caseContext,
  jevNumbers,
} from "../lib/cases.js";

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
        </div>
        <div className="text-right text-xs text-bone-500">
          <p>{whenLabel(item.created_at)}</p>
          {item.updated_at !== item.created_at && <p>updated {whenLabel(item.updated_at)}</p>}
        </div>
      </div>

      <p className="mt-2 whitespace-pre-wrap break-words text-sm text-bone-100">{item.message}</p>

      {item.contact && <p className="mt-1.5 text-xs text-bone-400">{item.contact}</p>}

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

      <div className="mt-3 flex flex-wrap items-center gap-3 border-t border-ink-700/60 pt-3">
        <StatusSelect value={item.status} onChange={change} disabled={busy} />
        {item.status === "resolved" && item.resolved_at && (
          <span className="text-xs text-bone-500">resolved {whenLabel(item.resolved_at)}</span>
        )}
        {busy && <Spinner className="h-3 w-3 text-gold-400" />}
      </div>
      {err && <p className="mt-2 text-xs text-rose-300">{err}</p>}
    </li>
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

  const onAuthError = () => {
    localStorage.removeItem(PASSCODE_KEY);
    setVerified(false);
    setError("Your passcode is no longer valid.");
  };

  const onChanged = (updated) => {
    setData((d) => (d ? { ...d, cases: d.cases.map((c) => (c.id === updated.id ? updated : c)) } : d));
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
        <button type="button" onClick={() => load(passcode, tab)} disabled={loading} className="btn-ghost !py-2">
          {loading ? <Spinner className="h-4 w-4" /> : <RefreshIcon className="h-4 w-4" />}
          Refresh
        </button>
      </div>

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

      <p className="mt-6 text-xs text-bone-500">
        {data?.last_check
          ? `Acknowledgement check last ran ${whenLabel(data.last_check)}.`
          : "Acknowledgement check has not run in this session."}
      </p>
    </div>
  );
}