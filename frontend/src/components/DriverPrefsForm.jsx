import { useState } from "react";

// A driver's own answers (4 Dec 2026), used on the staff Drivers page and on the driver's
// own profile page. "Not answered" never rules a driver out of an offer; only a clear no.

const TRI = [
  ["", "Not answered"],
  ["yes", "Yes"],
  ["no", "No"],
];
const toTri = (v) => (v === true ? "yes" : v === false ? "no" : "");
const fromTri = (v) => (v === "yes" ? true : v === "no" ? false : null);

export function DriverPrefsForm({ driver = {}, staff = false, busy = false, onSave, saveLabel = "Save" }) {
  const [f, setF] = useState(() => ({
    name: driver.name || "",
    phone: driver.phone || "",
    email: driver.email || "",
    car_plate: driver.car_plate || "",
    vehicle: driver.vehicle || "",
    priority_rank: driver.priority_rank ?? 100,
    active: driver.active ?? true,
    gender: driver.gender || "ask",
    food_policy: driver.food_policy || "ask",
    children_without_seat: driver.children_without_seat || "ask",
    max_large_bags: driver.max_large_bags ?? "",
    max_small_bags: driver.max_small_bags ?? "",
    helps_with_luggage: toTri(driver.helps_with_luggage),
    smoker: toTri(driver.smoker),
    meet_and_greet: toTri(driver.meet_and_greet),
  }));
  const set = (k) => (e) => setF((x) => ({ ...x, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.value }));

  const submit = (e) => {
    e.preventDefault();
    const out = {
      phone: f.phone.trim() || null,
      email: f.email.trim() || null,
      car_plate: f.car_plate.trim() || null,
      vehicle: f.vehicle.trim() || null,
      gender: f.gender,
      food_policy: f.food_policy,
      children_without_seat: f.children_without_seat,
      max_large_bags: f.max_large_bags === "" ? null : Number(f.max_large_bags),
      max_small_bags: f.max_small_bags === "" ? null : Number(f.max_small_bags),
      helps_with_luggage: fromTri(f.helps_with_luggage),
      smoker: fromTri(f.smoker),
      meet_and_greet: fromTri(f.meet_and_greet),
    };
    if (staff) {
      out.name = f.name.trim();
      out.priority_rank = Number(f.priority_rank) || 100;
      out.active = f.active;
    }
    onSave(out);
  };

  const row = "block text-sm text-bone-200";
  return (
    <form onSubmit={submit} className="space-y-3">
      {staff && (
        <label className={row}>
          Name
          <input className="field mt-1 w-full" value={f.name} onChange={set("name")} required maxLength={120} />
        </label>
      )}
      <div className="grid gap-3 sm:grid-cols-2">
        <label className={row}>
          Mobile (with country code)
          <input className="field mt-1 w-full" value={f.phone} onChange={set("phone")} inputMode="tel" placeholder="+65 9123 4567" />
        </label>
        <label className={row}>
          Email
          <input className="field mt-1 w-full" value={f.email} onChange={set("email")} type="email" />
        </label>
        <label className={row}>
          Car plate
          <input className="field mt-1 w-full" value={f.car_plate} onChange={set("car_plate")} />
        </label>
        <label className={row}>
          Vehicle
          <input className="field mt-1 w-full" value={f.vehicle} onChange={set("vehicle")} placeholder="Toyota Alphard" />
        </label>
      </div>

      <p className="label pt-2">Your answers</p>
      <label className={row}>
        Gender (some passengers ask for a lady driver)
        <select className="field mt-1 w-full" value={f.gender} onChange={set("gender")}>
          <option value="ask">Not answered</option>
          <option value="female">Female</option>
          <option value="male">Male</option>
        </select>
      </label>
      <label className={row}>
        Food and drink in your car
        <select className="field mt-1 w-full" value={f.food_policy} onChange={set("food_policy")}>
          <option value="ask">Not answered</option>
          <option value="allowed">Food and drink allowed</option>
          <option value="drinks_only">Drinks only</option>
          <option value="none">No food or drink</option>
        </select>
      </label>
      <label className={row}>
        Infants or children travelling without a child seat (whether or not you own one)
        <select className="field mt-1 w-full" value={f.children_without_seat} onChange={set("children_without_seat")}>
          <option value="ask">Not answered</option>
          <option value="accepts">I accept</option>
          <option value="declines">I decline</option>
        </select>
      </label>
      <div className="grid gap-3 sm:grid-cols-2">
        <label className={row}>
          Most large bags you take
          <input className="field mt-1 w-full" type="number" min="0" max="20" value={f.max_large_bags} onChange={set("max_large_bags")} />
        </label>
        <label className={row}>
          Most small bags you take
          <input className="field mt-1 w-full" type="number" min="0" max="20" value={f.max_small_bags} onChange={set("max_small_bags")} />
        </label>
      </div>
      <div className="grid gap-3 sm:grid-cols-3">
        {[
          ["helps_with_luggage", "Help load luggage"],
          ["smoker", "Smoker"],
          ["meet_and_greet", "Meet & Greet with placard"],
        ].map(([k, label]) => (
          <label key={k} className={row}>
            {label}
            <select className="field mt-1 w-full" value={f[k]} onChange={set(k)}>
              {TRI.map(([v, t]) => (
                <option key={v} value={v}>
                  {t}
                </option>
              ))}
            </select>
          </label>
        ))}
      </div>

      {staff && (
        <div className="grid gap-3 sm:grid-cols-2">
          <label className={row}>
            Priority rank (1 is offered first)
            <input className="field mt-1 w-full" type="number" min="1" max="9999" value={f.priority_rank} onChange={set("priority_rank")} />
          </label>
          <label className="flex items-center gap-2 pt-6 text-sm text-bone-200">
            <input type="checkbox" checked={f.active} onChange={set("active")} />
            Active (receives job offers)
          </label>
        </div>
      )}
      <button type="submit" disabled={busy} className="btn-gold">
        {saveLabel}
      </button>
    </form>
  );
}
