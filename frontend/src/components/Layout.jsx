import { BrandIcon, PhoneIcon, MailIcon, ChatIcon } from "./Icons.jsx";
import { Link } from "../lib/router.jsx";
import { ASSISTANT_URL, EXTERNAL_LINK_PROPS } from "../lib/links.js";

const DEMO_TAG = "class demo";

export function Header({ navigate, path, company }) {
  const nav = [
    { to: "/", label: "Book" },
    { to: "/track", label: "Track booking" },
    { to: "/chat", label: "Chat" },
    { to: "/cross-border", label: "Cross-border" },
    { to: "/admin", label: "Dispatch" },
    { to: "/admin/cases", label: "Cases" },
    { to: "/admin/drivers", label: "Drivers" },
    { to: "/admin/results", label: "Results" },
  ];

  // The company name carries a "class demo" tag — the app is a demonstration build, not
  // the live Nanyang Limousine booking system, and the label must be visible, not buried.
  const name = company?.name ?? "Nanyang Limousine";

  return (
    <header className="sticky top-0 z-30 border-b border-ink-800/90 bg-ink-950/85 backdrop-blur">
      <div className="mx-auto flex max-w-6xl items-center gap-4 px-5 py-3 sm:px-8">
        <Link to="/" navigate={navigate} className="flex min-w-0 items-center gap-2.5 text-gold-400">
          <BrandIcon className="h-9 w-9" alt="Nanyang Limousine crest" />
          <span className="min-w-0 leading-tight">
            <span className="flex flex-wrap items-baseline gap-x-1.5">
              <span className="display truncate text-sm font-semibold tracking-wide text-bone-50">
                {name}
              </span>
              <span className="shrink-0 rounded border border-ink-700 px-1 py-px text-[9px] font-semibold uppercase tracking-[0.12em] text-bone-400">
                {DEMO_TAG}
              </span>
            </span>
            <span className="block text-[10px] uppercase tracking-[0.2em] text-bone-500">
              Chauffeured hire
            </span>
          </span>
        </Link>

        <nav className="ml-auto hidden items-center lg:flex">
          {nav.map((item) => (
            <Link
              key={item.to}
              to={item.to}
              navigate={navigate}
              className={`whitespace-nowrap rounded-lg px-2 py-2 text-sm transition lg:px-2.5 ${
                path === item.to ? "text-bone-50" : "text-bone-400 hover:text-bone-200"
              }`}
            >
              {item.label}
            </Link>
          ))}
        </nav>

        <div className="ml-auto flex items-center gap-2 lg:ml-0">
          <a
            href={ASSISTANT_URL}
            {...EXTERNAL_LINK_PROPS}
            className="inline-flex items-center gap-2 rounded-xl bg-gold-500 px-3 py-2 text-xs font-semibold text-ink-950 transition hover:bg-gold-400 sm:px-3.5"
            aria-label="Talk to our AI assistant (opens in a new tab)"
            title="Talk to our AI assistant"
          >
            <ChatIcon className="h-4 w-4" />
            {/* Short label always, full label from 2xl: six nav items plus two buttons
                left the desktop bar wrapping its labels. */}
            <span className="hidden whitespace-nowrap sm:inline">
              <span className="2xl:hidden">AI assistant</span>
              <span className="hidden 2xl:inline">Talk to our AI assistant</span>
            </span>
          </a>

          <a
            href={`tel:${(company?.phone || "").replace(/\s/g, "")}`}
            aria-label={`Call ${company?.phone || "us"}`}
            className="inline-flex items-center gap-2 rounded-xl border border-gold-500/40 bg-gold-500/10 px-3 py-2 text-xs font-semibold text-gold-300 transition hover:bg-gold-500/15"
          >
            <PhoneIcon className="h-4 w-4" />
            <span className="hidden whitespace-nowrap xl:inline">{company?.phone || "Call us"}</span>
          </a>
        </div>
      </div>

      {/* Small screens get the nav on its own row — the header bar has no space for it. */}
      <nav className="no-scrollbar flex items-center gap-1 overflow-x-auto border-t border-ink-800/70 px-5 py-1.5 lg:hidden">
        {nav.map((item) => (
          <Link
            key={item.to}
            to={item.to}
            navigate={navigate}
            className={`whitespace-nowrap rounded-lg px-2.5 py-1.5 text-sm transition ${
              path === item.to ? "bg-ink-800 text-bone-50" : "text-bone-400 hover:text-bone-200"
            }`}
          >
            {item.label}
          </Link>
        ))}
      </nav>
    </header>
  );
}

export function Footer({ navigate, company }) {
  const name = company?.name ?? "Nanyang Limousine";

  return (
    <footer className="mt-auto border-t border-ink-800 bg-ink-950">
      <div className="mx-auto flex max-w-6xl flex-col gap-6 px-5 py-10 sm:flex-row sm:items-start sm:justify-between sm:px-8">
        <div className="flex items-start gap-2.5 text-gold-500/80">
          <BrandIcon className="h-8 w-8" />
          <div>
            <p className="flex flex-wrap items-baseline gap-x-1.5">
              <span className="display text-sm font-semibold text-bone-200">{name}</span>
              <span className="rounded border border-ink-700 px-1 py-px text-[9px] font-semibold uppercase tracking-[0.12em] text-bone-400">
                {DEMO_TAG}
              </span>
            </p>
            <p className="mt-0.5 text-xs text-bone-500">
              {company?.legal_name ?? ""}
              {company?.uen ? ` · UEN ${company.uen}` : ""}
            </p>
            {company?.address && <p className="mt-0.5 text-xs text-bone-500">{company.address}</p>}
          </div>
        </div>

        <div className="flex flex-col gap-2 text-sm text-bone-400">
          {company?.phone && (
            <a href={`tel:${company.phone.replace(/\s/g, "")}`} className="inline-flex items-center gap-1.5 hover:text-bone-100">
              <PhoneIcon className="h-4 w-4 text-bone-500" /> {company.phone}
            </a>
          )}
          {company?.email && (
            <a href={`mailto:${company.email}`} className="inline-flex items-center gap-1.5 hover:text-bone-100">
              <MailIcon className="h-4 w-4 text-bone-500" /> {company.email}
            </a>
          )}
          <div className="flex flex-wrap gap-x-4 gap-y-1 pt-1 text-xs">
            <Link to="/cross-border" navigate={navigate} className="text-bone-500 hover:text-bone-300">
              Cross-border rules
            </Link>
            <Link to="/admin" navigate={navigate} className="text-bone-500 hover:text-bone-300">
              Staff login
            </Link>
          </div>
        </div>
      </div>
      <div className="border-t border-ink-900">
        <p className="mx-auto max-w-6xl px-5 py-4 text-[11px] leading-relaxed text-bone-500 sm:px-8">
          © {new Date().getFullYear()} {company?.legal_name ?? name}. Fares in SGD. Exact
          quotations depend on route, timing, traffic, stops and trip details.
        </p>
      </div>
    </footer>
  );
}