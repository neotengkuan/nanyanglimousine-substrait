// Case-queue presentation helpers. Pure, so `node --test` can check them without a DOM.
//
// Colours are the app's reserved status palette. Every light also ships a text label, so
// the queue never depends on hue alone (the same rule the booking statuses follow).

export const LIGHT_META = {
  RED: {
    label: "RED",
    dot: "#d03b3b",
    className: "border-[#d03b3b]/50 bg-[#d03b3b]/10 text-[#e88585]",
    rank: 0,
  },
  AMBER: {
    label: "AMBER",
    dot: "#fab219",
    className: "border-[#fab219]/45 bg-[#fab219]/10 text-[#fab219]",
    rank: 1,
  },
  GREEN: {
    label: "GREEN",
    dot: "#0ca30c",
    className: "border-[#0ca30c]/50 bg-[#0ca30c]/10 text-[#5bcf5b]",
    rank: 2,
  },
};

export const CASE_STATUS_META = {
  new: { label: "New", dot: "#fab219" },
  in_progress: { label: "In progress", dot: "#3987e5" },
  resolved: { label: "Resolved", dot: "#0ca30c" },
};

export const ORIGIN_META = {
  chat: "Chat",
  ack: "Acknowledgement",
  check: "Check",
  whatsapp: "WhatsApp",
  email: "Email",
  phone: "Phone",
};

// The origins staff may type in themselves. The rest are set by the system (the server
// rejects them too — this list is only what the form offers).
export const MANUAL_ORIGINS = ["whatsapp", "email", "phone"];

export function lightMeta(light) {
  return (
    LIGHT_META[light] ?? {
      label: light,
      dot: "#7a7a7a",
      className: "border-ink-600 bg-ink-800 text-bone-400",
      rank: 3,
    }
  );
}

export function caseStatusMeta(status) {
  return CASE_STATUS_META[status] ?? { label: status, dot: "#7a7a7a" };
}

export function originLabel(origin) {
  return ORIGIN_META[origin] ?? origin;
}

// "23 Nov, 9:04 am" — the queue is scanned by eye, so the date is short.
const WHEN_FMT = new Intl.DateTimeFormat("en-SG", {
  day: "numeric",
  month: "short",
  hour: "numeric",
  minute: "2-digit",
  hour12: true,
});

export function whenLabel(iso) {
  if (!iso) return "—";
  const d = new Date(String(iso).replace(" ", "T"));
  return Number.isNaN(d.getTime()) ? "—" : WHEN_FMT.format(d);
}

// What a case is about, in one line: the booking it is linked to. A chat case's origin
// label already says "Chat", so a second "chat" here would add nothing.
export function caseContext(c) {
  return c.booking_reference || "";
}

// "4.0 / 2.0 / 0.06" — the Jev numbers, or an em dash when triage was unavailable.
export function jevNumbers(c) {
  const num = (v, digits) =>
    v === null || v === undefined ? "—" : Number(v).toFixed(digits);
  return `${num(c.urgency, 1)} / ${num(c.mood, 1)} / ${num(c.send_now, 2)}`;
}