// Same-origin API client. The ingress routes /api to the backend, so every call uses a
// relative path — never an absolute URL or VITE_API_URL.

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function request(path, { method = "GET", body, passcode, signal } = {}) {
  const headers = { Accept: "application/json" };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (passcode) headers["X-Admin-Passcode"] = passcode;

  let res;
  try {
    res = await fetch(`/api${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      signal,
    });
  } catch (err) {
    if (err.name === "AbortError") throw err;
    throw new ApiError("Could not reach the server. Check your connection and try again.", 0);
  }

  if (res.status === 204) return null;

  const text = await res.text();
  let data = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = null;
    }
  }

  if (!res.ok) {
    const detail = data?.detail;
    const message =
      typeof detail === "string"
        ? detail
        : Array.isArray(detail)
        ? detail.map((d) => d.msg).filter(Boolean).join("; ") || "Request failed."
        : "Something went wrong. Please try again.";
    throw new ApiError(message, res.status);
  }
  return data;
}

export const api = {
  company: () => request("/company"),
  fleet: () => request("/fleet"),
  policy: () => request("/policy"),
  crossBorder: () => request("/cross-border"),
  quote: (payload, signal) => request("/quote", { method: "POST", body: payload, signal }),
  createBooking: (payload) => request("/bookings", { method: "POST", body: payload }),
  getBooking: (reference) => request(`/bookings/${encodeURIComponent(reference)}`),

  chatStatus: () => request("/chat/status"),
  chat: (messages, phone, conversationId) =>
    request("/chat", { method: "POST", body: { messages, phone, conversation_id: conversationId } }),

  adminVerify: (passcode) => request("/admin/verify", { method: "POST", passcode }),
  adminStats: (passcode) => request("/admin/stats", { passcode }),
  adminBookings: (passcode, status) =>
    request(`/admin/bookings${status && status !== "all" ? `?status=${status}` : ""}`, { passcode }),
  adminMemory: (passcode) => request("/admin/customer-memory", { passcode }),
  adminDeleteMemory: (passcode, phoneDigits) =>
    request(`/admin/customer-memory/${encodeURIComponent(phoneDigits)}`, {
      method: "DELETE",
      passcode,
    }),
  adminPurgeMemory: (passcode) =>
    request("/admin/customer-memory/purge", { method: "POST", passcode }),
  adminUpdate: (passcode, id, payload) =>
    request(`/admin/bookings/${id}`, { method: "PATCH", body: payload, passcode }),

  // Staff case queue. "open" is the default view (new + in progress).
  adminCases: (passcode, status) =>
    request(`/admin/cases${status && status !== "open" ? `?status=${status}` : ""}`, { passcode }),
  adminCaseStatus: (passcode, id, status) =>
    request(`/admin/cases/${id}`, { method: "PATCH", body: { status }, passcode }),
  adminResend: (passcode, bookingId, role) =>
    request(`/admin/bookings/${bookingId}/resend`, { method: "POST", body: { role }, passcode }),
  adminAckLinks: (passcode, bookingId) =>
    request(`/admin/cases/booking/${bookingId}/links`, { passcode }),
  adminRunCheck: (passcode) => request("/admin/cases/check", { method: "POST", passcode }),
  adminCaseWhatsApp: (passcode, caseId, role = "driver") =>
    request(`/admin/cases/${caseId}/whatsapp?role=${encodeURIComponent(role)}`, { passcode }),
  adminWhatsAppDue: (passcode) => request("/admin/whatsapp/due", { passcode }),
  adminWhatsAppSent: (passcode, bookingId, kind, role, offerId) =>
    request("/admin/whatsapp/sent", {
      method: "POST",
      body: { booking_id: bookingId, kind, role, offer_id: offerId ?? null },
      passcode,
    }),
  adminDrivers: (passcode) => request("/admin/drivers", { passcode }),
  adminCreateDriver: (passcode, payload) => request("/admin/drivers", { method: "POST", body: payload, passcode }),
  adminUpdateDriver: (passcode, id, payload) =>
    request(`/admin/drivers/${id}`, { method: "PATCH", body: payload, passcode }),
  adminOffers: (passcode, bookingId) => request(`/admin/bookings/${bookingId}/offers`, { passcode }),
  adminStartOffers: (passcode, bookingId) =>
    request(`/admin/bookings/${bookingId}/offers`, { method: "POST", passcode }),
  adminStopOffers: (passcode, bookingId) =>
    request(`/admin/bookings/${bookingId}/offers`, { method: "DELETE", passcode }),
  adminResults: (passcode) => request("/admin/results", { passcode }),
  adminResultsSettings: (passcode, payload) =>
    request("/admin/results/settings", { method: "PUT", body: payload, passcode }),
  adminCreateCase: (passcode, payload) =>
    request("/admin/cases", { method: "POST", body: payload, passcode }),

  // Public acknowledgement page — the token is the credential.
  ackGet: (token) => request(`/ack/${encodeURIComponent(token)}`),
  ackSubmit: (token, payload) =>
    request(`/ack/${encodeURIComponent(token)}`, { method: "POST", body: payload }),
  ackDetails: (token) => request(`/ack/${encodeURIComponent(token)}/details`),
  ackMessage: (token, payload) =>
    request(`/ack/${encodeURIComponent(token)}/message`, { method: "POST", body: payload }),
  ackSaveDetails: (token, payload) =>
    request(`/ack/${encodeURIComponent(token)}/details`, { method: "POST", body: payload }),

  // Job offer and driver profile pages — the token is the credential (4 Dec 2026).
  offerGet: (token) => request(`/offer/${encodeURIComponent(token)}`),
  offerAnswer: (token, action) =>
    request(`/offer/${encodeURIComponent(token)}`, { method: "POST", body: { action } }),
  driverGet: (token) => request(`/driver/${encodeURIComponent(token)}`),
  driverSave: (token, payload) =>
    request(`/driver/${encodeURIComponent(token)}`, { method: "PUT", body: payload }),
};