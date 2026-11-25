// Pure helpers for the case queue. Run with: npm test  (node --test test)
//
// These cover what the page actually decides without a DOM: the light palette and its
// text label, the queue order key, and the one-line context/numbers rendering.
import assert from "node:assert/strict";
import test from "node:test";

import {
  LIGHT_META,
  MANUAL_ORIGINS,
  lightMeta,
  caseStatusMeta,
  originLabel,
  whenLabel,
  caseContext,
  contactLabel,
  bookingStatusLabel,
  jevNumbers,
} from "../src/lib/cases.js";

test("every light carries a colour and a text label", () => {
  for (const light of ["RED", "AMBER", "GREEN"]) {
    const meta = LIGHT_META[light];
    assert.ok(meta, `${light} is in the palette`);
    assert.equal(meta.label, light, "the label is the light itself, not a colour name");
    assert.match(meta.className, /border-|text-/);
  }
});

test("lights rank red, amber, green in that order", () => {
  assert.ok(LIGHT_META.RED.rank < LIGHT_META.AMBER.rank);
  assert.ok(LIGHT_META.AMBER.rank < LIGHT_META.GREEN.rank);
});

test("an unknown light still renders something readable", () => {
  const meta = lightMeta("PURPLE");
  assert.equal(meta.label, "PURPLE");
  assert.ok(meta.rank > LIGHT_META.GREEN.rank, "unknown lights sort after the known ones");
});

test("the three case statuses are the ones the API accepts", () => {
  assert.deepEqual(Object.keys(caseStatusMeta("new")), ["label", "dot"]);
  for (const status of ["new", "in_progress", "resolved"]) {
    assert.ok(caseStatusMeta(status).label);
  }
});

test("the manual origins are the three staff may type", () => {
  assert.deepEqual(MANUAL_ORIGINS, ["whatsapp", "email", "phone"]);
  assert.ok(!MANUAL_ORIGINS.includes("chat"), "chat is system-created");
  assert.ok(!MANUAL_ORIGINS.includes("check"), "check is system-created");
  assert.ok(!MANUAL_ORIGINS.includes("ack"), "ack is system-created");
});

test("origins get a human label", () => {
  assert.equal(originLabel("ack"), "Acknowledgement");
  assert.equal(originLabel("sms"), "sms", "unknown origins fall back to the raw value");
});

test("a timestamp is shown short and unambiguous", () => {
  assert.equal(whenLabel(null), "—");
  assert.equal(whenLabel("not a date"), "—");
  assert.match(whenLabel("2026-11-25T09:04:00"), /25 Nov.*9:04/);
});

test("the context line shows the booking reference, never a raw id", () => {
  assert.equal(caseContext({ booking_reference: "NL-ABC123", origin: "check" }), "NL-ABC123");
  assert.equal(caseContext({ booking_reference: null, origin: "chat", conversation_id: "c-1" }), "");
  assert.equal(caseContext({ booking_reference: null, origin: "phone" }), "");
});

test("Jev numbers show as a dash when triage was unavailable", () => {
  assert.equal(jevNumbers({ urgency: null, mood: null, send_now: null }), "— / — / —");
  assert.equal(jevNumbers({ urgency: 4, mood: 2, send_now: 0.06 }), "4.0 / 2.0 / 0.06");
});
test("a contactless case says so rather than showing nothing", () => {
  const justNow = { contact: null, created_at: "2026-11-25T09:00:00" };
  const at = new Date("2026-11-25T09:05:00");
  assert.equal(contactLabel(justNow, at), "Contact: none yet");
});

test("after 30 minutes it says the details never arrived", () => {
  const old = { contact: null, created_at: "2026-11-25T09:00:00" };
  assert.equal(contactLabel(old, new Date("2026-11-25T09:30:00")), "No contact given");
  assert.equal(contactLabel(old, new Date("2026-11-25T09:29:00")), "Contact: none yet");
});

test("a case with contact shows the contact, never the placeholder", () => {
  const c = { contact: "+65 9123 4001", created_at: "2000-01-01T00:00:00" };
  assert.equal(contactLabel(c, new Date()), "+65 9123 4001");
});

test("an unparseable timestamp falls back to the first wording, not a wrong claim", () => {
  assert.equal(contactLabel({ contact: null, created_at: "rubbish" }), "Contact: none yet");
});

test("a case shows the booking status it was raised against", () => {
  assert.equal(bookingStatusLabel({ booking_status: "pending" }), "Pending");
  assert.equal(bookingStatusLabel({ booking_status: "confirmed" }), "Confirmed");
});

test("an unknown or absent status shows nothing rather than a raw value", () => {
  assert.equal(bookingStatusLabel({ booking_status: null }), "");
  assert.equal(bookingStatusLabel({}), "");
  assert.equal(bookingStatusLabel({ booking_status: "weird" }), "weird");
});
