export function money(cents, currency = "SGD") {
  if (cents === null || cents === undefined) return "—";
  const value = (cents / 100).toLocaleString("en-SG", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  return `${currency === "SGD" ? "S$" : currency + " "}${value}`;
}

const DATE_FMT = new Intl.DateTimeFormat("en-SG", {
  weekday: "short",
  day: "numeric",
  month: "short",
  year: "numeric",
});

const TIME_FMT = new Intl.DateTimeFormat("en-SG", {
  hour: "numeric",
  minute: "2-digit",
  hour12: true,
});

// Bookings arrive as local wall-clock strings ("2026-12-01T19:30:00"). Parsing them as
// local keeps what the customer typed, rather than shifting it by a timezone offset.
export function parseLocal(iso) {
  if (!iso) return null;
  if (iso instanceof Date) return iso;
  const d = new Date(String(iso));
  return Number.isNaN(d.getTime()) ? null : d;
}

export function formatDateTime(iso) {
  const d = parseLocal(iso);
  if (!d) return "—";
  return `${DATE_FMT.format(d)} · ${TIME_FMT.format(d)}`;
}

export function formatDate(iso) {
  const d = parseLocal(iso);
  return d ? DATE_FMT.format(d) : "—";
}

export function formatTime(iso) {
  const d = parseLocal(iso);
  return d ? TIME_FMT.format(d) : "—";
}

export function hoursLabel(hours) {
  const n = Number(hours);
  if (!Number.isFinite(n)) return "—";
  const rounded = Math.round(n * 10) / 10;
  return `${rounded % 1 === 0 ? rounded.toFixed(0) : rounded.toFixed(1)} hr${rounded === 1 ? "" : "s"}`;
}

// Convert a Date to the value format an <input type="datetime-local"> expects.
export function toDateTimeLocal(date) {
  const pad = (n) => String(n).padStart(2, "0");
  return (
    `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}` +
    `T${pad(date.getHours())}:${pad(date.getMinutes())}`
  );
}

export function defaultPickupLocal() {
  const d = new Date();
  d.setDate(d.getDate() + 1);
  d.setHours(9, 0, 0, 0);
  return toDateTimeLocal(d);
}

// Workflow states. Status colours are reserved and always shipped with a text label, so
// the state never depends on hue alone. Values are the reference status palette plus one
// categorical blue for "confirmed" (pending/problem states keep the reserved hues).
export const STATUS_META = {
  pending: {
    label: "Pending",
    dot: "#fab219", // warning
    className: "border-[#fab219]/40 bg-[#fab219]/10 text-[#fab219]",
  },
  confirmed: {
    label: "Confirmed",
    dot: "#3987e5",
    className: "border-[#3987e5]/45 bg-[#3987e5]/10 text-[#8fbdf0]",
  },
  in_progress: {
    label: "In progress",
    dot: "#9085e9",
    className: "border-[#9085e9]/45 bg-[#9085e9]/10 text-[#c0b7f4]",
  },
  completed: {
    label: "Completed",
    dot: "#0ca30c", // good
    className: "border-[#0ca30c]/50 bg-[#0ca30c]/10 text-[#5bcf5b]",
  },
  cancelled: {
    label: "Cancelled",
    dot: "#d03b3b", // critical
    className: "border-[#d03b3b]/50 bg-[#d03b3b]/10 text-[#e88585]",
  },
};

// Progress ramp for the tracking page: one hue (blue), light -> dark, validated as an
// ordinal ramp on the dark surface.
export const PROGRESS_RAMP = ["#86b6ef", "#3987e5", "#184f95"];

export function statusMeta(status) {
  return STATUS_META[status] ?? { label: status, className: "border-ink-600 bg-ink-800 text-bone-400" };
}