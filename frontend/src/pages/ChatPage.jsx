import { useEffect, useRef, useState } from "react";
import { api } from "../lib/api.js";
import { ChatIcon, ArrowRightIcon, CheckIcon, InfoIcon } from "../components/Icons.jsx";
import { Notice, Spinner } from "../components/ui.jsx";
import { money, formatDateTime } from "../lib/format.js";
import { serviceLabel } from "../lib/labels.js";

const GREETING = {
  role: "assistant",
  content:
    "Hello! I can help you choose a service and book a car. Where would you like to be picked up, and roughly when?",
};

// A fresh id per conversation, so a case the server raises can point back at the chat it
// came from. Not persisted: reloading the page is a new conversation (and a new id).
function newConversationId() {
  try {
    return crypto.randomUUID();
  } catch {
    // Older browsers without crypto.randomUUID still work; the id is a handle, not a key.
    return "c-" + Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 10);
  }
}

// The transcript lives in component state and is sent in full with every turn — the
// server keeps no session. Nothing is stored in the browser.
export default function ChatPage({ navigate, company }) {
  const [messages, setMessages] = useState([GREETING]);
  const [input, setInput] = useState("");
  const [phone, setPhone] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [status, setStatus] = useState(null);
  const [booking, setBooking] = useState(null);
  const [remembered, setRemembered] = useState(false);
  const [conversationId, setConversationId] = useState(newConversationId);
  const endRef = useRef(null);

  useEffect(() => {
    api.chatStatus().then(setStatus).catch(() => setStatus({ configured: false }));
  }, []);

  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [messages, busy]);

  const send = async (e) => {
    e?.preventDefault();
    const text = input.trim();
    if (!text || busy) return;

    const next = [...messages, { role: "user", content: text }];
    setMessages(next);
    setInput("");
    setError("");
    setBusy(true);

    try {
      // The full transcript goes up, not just the latest line.
      const res = await api.chat(next, phone.trim() || undefined, conversationId);
      setMessages([...next, { role: "assistant", content: res.reply }]);
      if (res.booking) setBooking(res.booking);
      if (res.remembered) setRemembered(true);
    } catch (err) {
      setError(err.message);
      // Put the failed message back so the customer can retry without retyping.
      setMessages(messages);
      setInput(text);
    } finally {
      setBusy(false);
    }
  };

  const reset = () => {
    setMessages([GREETING]);
    setBooking(null);
    setRemembered(false);
    setError("");
    setInput("");
    // A new conversation gets a new id: a case from the old one must not keep pointing at
    // a transcript the customer has discarded.
    setConversationId(newConversationId());
  };

  const disabled = status?.configured === false;

  return (
    <div className="mx-auto max-w-3xl px-5 py-10 sm:px-8">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <p className="eyebrow">Assistant</p>
          <h1 className="display mt-2 text-3xl font-semibold text-bone-50">Book with our AI assistant</h1>
          <p className="mt-1.5 max-w-xl text-sm text-bone-500">
            Tell us where and when. We&apos;ll quote our published base fares and can create the
            booking for you.
          </p>
        </div>
        <button type="button" onClick={reset} className="btn-ghost !py-2 !text-xs">
          Start over
        </button>
      </div>

      {disabled && (
        <div className="mt-5">
          <Notice kind="warn">
            The assistant isn&apos;t switched on yet — one configuration step is missing on the
            server. You can still book in the usual way.
          </Notice>
        </div>
      )}

      {/* Transcript */}
      <div className="card mt-6 flex flex-col">
        <div className="flex-1 space-y-4 overflow-y-auto px-4 py-5 sm:px-5" style={{ maxHeight: "26rem" }}>
          {messages.map((m, i) => (
            <div
              key={i}
              className={`flex gap-2.5 ${m.role === "user" ? "justify-end" : "justify-start"}`}
            >
              {m.role === "assistant" && (
                <span className="mt-0.5 flex h-7 w-7 shrink-0 items-center justify-center rounded-full border border-gold-500/40 bg-gold-500/10 text-gold-400">
                  <ChatIcon className="h-4 w-4" />
                </span>
              )}
              <div
                className={`max-w-[85%] whitespace-pre-wrap rounded-2xl px-4 py-2.5 text-sm leading-relaxed ${
                  m.role === "user"
                    ? "bg-gold-500 text-ink-950"
                    : "border border-ink-700/80 bg-ink-950/60 text-bone-200"
                }`}
              >
                {m.content}
              </div>
            </div>
          ))}

          {busy && (
            <div className="flex items-center gap-2.5 text-sm text-bone-500">
              <span className="flex h-7 w-7 items-center justify-center rounded-full border border-gold-500/40 bg-gold-500/10 text-gold-400">
                <ChatIcon className="h-4 w-4" />
              </span>
              <Spinner className="h-4 w-4 text-gold-400" /> Thinking…
            </div>
          )}
          <div ref={endRef} />
        </div>

        <form onSubmit={send} className="border-t border-ink-700/70 p-3 sm:p-4">
          {error && <div className="mb-3"><Notice kind="error">{error}</Notice></div>}
          <div className="flex gap-2">
            <input
              aria-label="Your message"
              className="field flex-1"
              placeholder={disabled ? "Assistant unavailable" : "Type your message…"}
              value={input}
              onChange={(e) => setInput(e.target.value)}
              disabled={busy || disabled}
              maxLength={2000}
            />
            <button type="submit" disabled={busy || disabled || !input.trim()} className="btn-gold shrink-0">
              Send <ArrowRightIcon className="h-4 w-4" />
            </button>
          </div>
          <details className="mt-2.5">
            <summary className="cursor-pointer text-xs text-bone-500 hover:text-bone-400">
              Already booked with us? Add your phone number
            </summary>
            <p className="mt-1.5 text-[11px] leading-relaxed text-bone-500">
              If we have your number on file, the assistant can use your usual pickup and
              preferred vehicle. It only saves anything new when you agree to it.
            </p>
            <input
              aria-label="Phone number"
              className="field mt-2 !py-2 !text-xs"
              placeholder="+65 9123 4567"
              value={phone}
              onChange={(e) => setPhone(e.target.value)}
              maxLength={40}
            />
          </details>
        </form>
      </div>

      {/* A completed booking */}
      {booking && (
        <div className="card mt-5 overflow-hidden border-emerald-500/30">
          <div className="flex items-center gap-2 border-b border-ink-700/70 bg-emerald-500/[0.07] px-5 py-3">
            <CheckIcon className="h-4 w-4 text-emerald-300" />
            <p className="text-sm font-medium text-emerald-200">Booking created</p>
          </div>
          <div className="px-5 py-4">
            <dl className="grid gap-2 text-sm sm:grid-cols-2">
              <div>
                <dt className="text-[11px] uppercase tracking-wide text-bone-500">Reference</dt>
                <dd className="display text-lg font-semibold tracking-wide text-gold-300">{booking.reference}</dd>
              </div>
              <div>
                <dt className="text-[11px] uppercase tracking-wide text-bone-500">Estimated total</dt>
                <dd className="font-medium text-gold-300">{money(booking.quoted_total_cents, booking.currency)}</dd>
              </div>
              <div>
                <dt className="text-[11px] uppercase tracking-wide text-bone-500">Service</dt>
                <dd className="text-bone-200">{serviceLabel(booking.service_type)}</dd>
              </div>
              <div>
                <dt className="text-[11px] uppercase tracking-wide text-bone-500">Pickup</dt>
                <dd className="text-bone-200">{formatDateTime(booking.pickup_at)}</dd>
              </div>
            </dl>
            <button
              type="button"
              onClick={() => navigate(`/track?ref=${encodeURIComponent(booking.reference)}`)}
              className="btn-gold mt-4 w-full !py-2.5"
            >
              Track this booking
            </button>
          </div>
        </div>
      )}

      {remembered && (
        <div className="mt-4">
          <Notice kind="success">
            Saved — next time you give this number, we&apos;ll remember your details.
          </Notice>
        </div>
      )}

      <p className="mt-5 flex items-start gap-2 text-[11px] leading-relaxed text-bone-500">
        <InfoIcon className="mt-0.5 h-3.5 w-3.5 shrink-0" />
        The assistant quotes our published base fares only. Distance-based fees and extra
        stops are confirmed by staff once your route is known. Final price, vehicle, driver
        and timing are subject to staff confirmation. Need a human? Call {company?.phone}.
      </p>
    </div>
  );
}