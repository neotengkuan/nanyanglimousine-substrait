// Presentation-only labels. Never prices — those all come from the API, which reads
// knowledge.json. If a label is missing, the raw value is shown rather than guessed.

export const SERVICE_LABELS = {
  point_to_point: "Point-to-Point Transfer",
  airport_arrival: "Arrival Booking",
  airport_departure: "Airport Departure",
  hourly_charter: "Hourly Charter",
};

export const SERVICE_HINTS = {
  point_to_point: "A single pickup and one destination, islandwide.",
  airport_arrival: "Priced from your flight landing time, with 60 minutes free waiting.",
  airport_departure: "We collect you and take you to the airport.",
  hourly_charter: "Your car and chauffeur by the hour, for as many stops as you need.",
};

export function serviceLabel(key) {
  return SERVICE_LABELS[key] ?? key;
}

export function toggleLabel(addon) {
  return addon?.rule_en ?? "";
}