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

// How a case's contact line reads on the queue.
//
// A contactless case is the one that most needs a person's eye, so it says so rather than
// showing nothing. After the grace period it says the details never arrived, which is the
// signal to call the number the customer was given.
const CONTACT_GRACE_MINUTES = 30;

export function contactLabel(c, now = new Date()) {
  if (c.contact) return c.contact;
  const created = new Date(String(c.created_at || "").replace(" ", "T"));
  if (Number.isNaN(created.getTime())) return "Contact: none yet";
  const minutes = (now.getTime() - created.getTime()) / 60000;
  return minutes >= CONTACT_GRACE_MINUTES
    ? "No contact given"
    : "Contact: none yet";
}

export const CONTACT_GRACE = CONTACT_GRACE_MINUTES;


// The booking's status when the case was raised, e.g. "Pending" or "Confirmed".
//
// A "booking not confirmed" or "no driver assigned" case is much easier to act on when the
// status is visible next to it, and a case with no booking has nothing to show.
export function bookingStatusLabel(c) {
  if (!c.booking_status) return "";
  const known = { pending: "Pending", confirmed: "Confirmed", in_progress: "In progress",
                  completed: "Completed", cancelled: "Cancelled" };
  return known[c.booking_status] ?? c.booking_status;
}
