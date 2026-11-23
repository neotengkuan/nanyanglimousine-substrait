// Inline stroke icons — no icon dependency, no extra bundle weight.
const base = {
  fill: "none",
  stroke: "currentColor",
  strokeWidth: 1.6,
  strokeLinecap: "round",
  strokeLinejoin: "round",
  viewBox: "0 0 24 24",
  "aria-hidden": true,
};

const Icon = ({ paths, className = "h-5 w-5", ...rest }) => (
  <svg {...base} className={className} {...rest}>
    {paths}
  </svg>
);

export const CarIcon = (p) => (
  <Icon
    {...p}
    paths={
      <>
        <path d="M5 17h14M6.5 17v2.5M17.5 17v2.5" />
        <path d="M3.5 13.5 5 9.2A2.6 2.6 0 0 1 7.5 7.4h9a2.6 2.6 0 0 1 2.5 1.8l1.5 4.3v2.2a1.3 1.3 0 0 1-1.3 1.3H4.8a1.3 1.3 0 0 1-1.3-1.3v-2.2Z" />
        <path d="M5.2 13.5h13.6" />
        <circle cx="7.6" cy="15.2" r=".4" fill="currentColor" />
        <circle cx="16.4" cy="15.2" r=".4" fill="currentColor" />
      </>
    }
  />
);

export const ClockIcon = (p) => (
  <Icon {...p} paths={<><circle cx="12" cy="12" r="8.5" /><path d="M12 7.6V12l3 1.8" /></>} />
);

export const PinIcon = (p) => (
  <Icon
    {...p}
    paths={<><path d="M12 21s6.5-5.3 6.5-10.2A6.5 6.5 0 0 0 5.5 10.8C5.5 15.7 12 21 12 21Z" /><circle cx="12" cy="10.6" r="2.4" /></>}
  />
);

export const PlaneIcon = (p) => (
  <Icon
    {...p}
    paths={<path d="M10.4 13.6 3 11.6l1.4-1.6 5.6.7 3.4-4.1a1.6 1.6 0 0 1 2.4 2.1l-3 4.2.9 5.5-1.5 1.4-2.1-7.2" />}
  />
);

export const UsersIcon = (p) => (
  <Icon
    {...p}
    paths={<><circle cx="9.5" cy="8.5" r="3" /><path d="M3.8 19a5.8 5.8 0 0 1 11.4 0" /><path d="M16.2 6.2a3 3 0 0 1 0 5.9M17.4 14.2A5.2 5.2 0 0 1 20.6 19" /></>}
  />
);

export const BagIcon = (p) => (
  <Icon
    {...p}
    paths={<><rect x="4.5" y="8" width="15" height="11.5" rx="2" /><path d="M9 8V6.6A2.1 2.1 0 0 1 11.1 4.5h1.8A2.1 2.1 0 0 1 15 6.6V8" /><path d="M9.5 12v3.2M14.5 12v3.2" /></>}
  />
);

export const CheckIcon = (p) => (
  <Icon {...p} paths={<path d="m5 12.8 4.2 4.2L19 7.4" />} />
);

export const ArrowRightIcon = (p) => (
  <Icon {...p} paths={<><path d="M4.5 12h15" /><path d="m13.6 6.2 5.9 5.8-5.9 5.8" /></>} />
);

export const RefreshIcon = (p) => (
  <Icon
    {...p}
    paths={<><path d="M20 12a8 8 0 1 1-2.6-5.9" /><path d="M20 4.2V9h-4.8" /></>}
  />
);

export const SearchIcon = (p) => (
  <Icon {...p} paths={<><circle cx="11" cy="11" r="6.2" /><path d="m15.6 15.6 3.9 3.9" /></>} />
);

export const LockIcon = (p) => (
  <Icon
    {...p}
    paths={<><rect x="5" y="10.5" width="14" height="9" rx="2" /><path d="M8.4 10.5V8.2a3.6 3.6 0 0 1 7.2 0v2.3" /></>}
  />
);

export const PhoneIcon = (p) => (
  <Icon
    {...p}
    paths={<path d="M6.2 4.5h2.6l1.4 3.4-1.8 1.4a10 10 0 0 0 4.9 4.9l1.4-1.8 3.4 1.4v2.6a1.8 1.8 0 0 1-2 1.8A14.6 14.6 0 0 1 4.4 6.5a1.8 1.8 0 0 1 1.8-2Z" />}
  />
);

export const MailIcon = (p) => (
  <Icon
    {...p}
    paths={<><rect x="3.5" y="5.8" width="17" height="12.4" rx="2" /><path d="m4.4 7.2 7.6 5.4 7.6-5.4" /></>}
  />
);


export const InfoIcon = (p) => (
  <Icon {...p} paths={<><circle cx="12" cy="12" r="8.5" /><path d="M12 11v5.2" /><circle cx="12" cy="8.1" r=".55" fill="currentColor" /></>} />
);

export const ShieldIcon = (p) => (
  <Icon
    {...p}
    paths={<><path d="M12 3.6 19 6.3v5.3c0 4.3-2.9 7.6-7 8.8-4.1-1.2-7-4.5-7-8.8V6.3Z" /><path d="m9.2 12.1 2 2 3.6-3.9" /></>}
  />
);

export const ExternalIcon = (p) => (
  <Icon {...p} paths={<><path d="M14 5h5v5" /><path d="M19 5 11 13" /><path d="M18.4 14.2V18a1.6 1.6 0 0 1-1.6 1.6H5.6A1.6 1.6 0 0 1 4 18V6.8A1.6 1.6 0 0 1 5.6 5.2H9.4" /></>} />
);

export const ChatIcon = (p) => (
  <Icon
    {...p}
    paths={<><path d="M20.5 11.6c0 3.9-3.8 7-8.5 7a9.9 9.9 0 0 1-2.6-.34L4.5 19.5l1.3-3.3a6.6 6.6 0 0 1-2.3-4.6c0-3.9 3.8-7 8.5-7s8.5 3.1 8.5 7Z" /><circle cx="9.4" cy="11.6" r=".6" fill="currentColor" /><circle cx="12" cy="11.6" r=".6" fill="currentColor" /><circle cx="14.6" cy="11.6" r=".6" fill="currentColor" /></>}
  />
);

// The company mark. The supplied artwork is opaque (no alpha), so it is masked to a
// circle — a square block of its #272B36 background would otherwise sit visibly against
// the page's near-black. The image is 256px, so it stays sharp well past 2x on a 36px tile.
export const BrandIcon = ({ className = "h-9 w-9", alt = "" }) => (
  <span
    className={`relative inline-flex shrink-0 items-center justify-center overflow-hidden rounded-full ${className}`}
    style={{ boxShadow: "inset 0 0 0 1px rgba(200,151,60,0.25)" }}
  >
    <img
      src="/nanyang-icon.png"
      alt={alt}
      width={256}
      height={256}
      className="h-full w-full object-cover"
      decoding="async"
      loading="eager"
    />
  </span>
);
