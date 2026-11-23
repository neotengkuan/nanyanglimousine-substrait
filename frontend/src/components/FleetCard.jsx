import { money } from "../lib/format.js";
import { CheckIcon, UsersIcon, BagIcon } from "./Icons.jsx";

// A photo per vehicle class, where we have one. Keyed by knowledge.json vehicle key so
// the image follows the data rather than a hard-coded card order.
const VEHICLE_PHOTOS = {
  toyota_alphard_vellfire: {
    src: "/photos/alphard-interior.jpg",
    alt: "The tan leather captain's chairs with footrests and ambient ceiling lighting in the Toyota Alphard / Vellfire cabin",
    width: 800,
    height: 1000,
  },
  mercedes_v_series: {
    src: "/photos/mercedes-interior.jpg",
    alt: "The black leather rear seats, wood trim and blue ambient lighting of the Mercedes V Series cabin at night",
    width: 900,
    height: 506,
  },
};

export default function FleetCard({ vehicle, capacity, selected, onSelect, currency }) {
  const photo = VEHICLE_PHOTOS[vehicle.key];

  return (
    <button
      type="button"
      onClick={() => onSelect(vehicle.key)}
      aria-pressed={selected}
      className={`group relative w-full overflow-hidden rounded-2xl border p-5 text-left transition ${
        selected
          ? "border-gold-500/70 bg-gold-500/[0.06] shadow-lift"
          : "border-ink-700/80 bg-ink-900/60 hover:border-ink-600 hover:bg-ink-900"
      }`}
    >
      {photo && (
        <img
          src={photo.src}
          alt={photo.alt}
          width={photo.width}
          height={photo.height}
          loading="lazy"
          decoding="async"
          className="-mx-5 -mt-5 mb-4 aspect-[4/3] w-[calc(100%+2.5rem)] max-w-none rounded-t-2xl object-cover"
        />
      )}

      {/* The tick sits below the photo so it never covers the image. */}
      <span
        className={`absolute right-4 flex h-6 w-6 items-center justify-center rounded-full border transition ${
          photo ? "top-[calc(75%+1rem)]" : "top-4"
        } ${selected ? "border-gold-500 bg-gold-500 text-ink-950" : "border-ink-600 text-transparent"}`}
      >
        <CheckIcon className="h-3.5 w-3.5" />
      </span>

      <p className="eyebrow">Up to {capacity?.passengers ?? 6} passengers</p>
      <h3 className="display mt-1.5 pr-8 text-xl font-semibold text-bone-50">{vehicle.name}</h3>

      <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1.5 text-xs text-bone-400">
        <span className="inline-flex items-center gap-1.5">
          <UsersIcon className="h-4 w-4" /> {capacity?.passengers ?? 6} seats
        </span>
        <span className="inline-flex items-center gap-1.5">
          <BagIcon className="h-4 w-4" />
          {capacity ? `${capacity.large_luggage} large + ${capacity.small_luggage} small` : "luggage"} bags
        </span>
      </div>

      <dl className="mt-4 space-y-1.5 border-t border-ink-700/70 pt-3 text-xs">
        <div className="flex justify-between gap-2">
          <dt className="text-bone-500">Point-to-point</dt>
          <dd className="tabular-nums text-bone-200">{money(vehicle.prices.point_to_point * 100, currency)}</dd>
        </div>
        <div className="flex justify-between gap-2">
          <dt className="text-bone-500">Airport arrival</dt>
          <dd className="tabular-nums text-bone-200">{money(vehicle.prices.airport_arrival * 100, currency)}</dd>
        </div>
        <div className="flex justify-between gap-2">
          <dt className="text-bone-500">Airport departure</dt>
          <dd className="tabular-nums text-bone-200">{money(vehicle.prices.airport_departure * 100, currency)}</dd>
        </div>
        <div className="flex justify-between gap-2">
          <dt className="text-bone-500">Hourly from</dt>
          <dd className="tabular-nums font-medium text-gold-300">
            {money(vehicle.prices.hourly_charter_from * 100, currency)}
            <span className="font-normal text-bone-500">/hr</span>
          </dd>
        </div>
      </dl>
    </button>
  );
}