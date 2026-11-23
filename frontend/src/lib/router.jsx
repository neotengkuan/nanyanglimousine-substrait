import { useCallback, useEffect, useState } from "react";

const normalise = (value) => value.replace(/\/+$/, "") || "/";

// Tiny history router. nginx serves index.html for every path, so client routes are
// real URLs (/track, /admin) and deep links work.
//
// The route is only the pathname: `navigate("/track?ref=NL-ABC123")` pushes the full
// URL (query and all) but the route stays "/track", and the query is read from
// window.location. Storing "?ref=…" in the route is what makes that deep link 404.
export function useRoute() {
  const read = () => normalise(window.location.pathname);
  const [path, setPath] = useState(read);

  useEffect(() => {
    const sync = () => setPath(read());
    window.addEventListener("popstate", sync);
    return () => window.removeEventListener("popstate", sync);
  }, []);

  const navigate = useCallback((to, { replace = false } = {}) => {
    const target = new URL(to, window.location.origin);
    const nextPath = normalise(target.pathname);
    const sameUrl = target.pathname + target.search === window.location.pathname + window.location.search;
    if (sameUrl) return;

    window.history[replace ? "replaceState" : "pushState"]({}, "", target.pathname + target.search + target.hash);
    setPath(nextPath);
    window.scrollTo({ top: 0, behavior: "instant" });
  }, []);

  return [path, navigate];
}

export const Link = ({ to, navigate, className, children, ...rest }) => (
  <a
    href={to}
    className={className}
    onClick={(e) => {
      if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
      e.preventDefault();
      navigate(to);
    }}
    {...rest}
  >
    {children}
  </a>
);