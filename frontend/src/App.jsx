import { useEffect, useState } from "react";
import { api } from "./lib/api.js";
import { useRoute } from "./lib/router.jsx";
import { Header, Footer } from "./components/Layout.jsx";
import HomePage from "./pages/HomePage.jsx";
import TrackPage from "./pages/TrackPage.jsx";
import AdminPage from "./pages/AdminPage.jsx";
import CasesPage from "./pages/CasesPage.jsx";
import ResultsPage from "./pages/ResultsPage.jsx";
import DriversPage from "./pages/DriversPage.jsx";
import DriverProfilePage from "./pages/DriverProfilePage.jsx";
import OfferPage from "./pages/OfferPage.jsx";
import AckPage from "./pages/AckPage.jsx";
import CrossBorderPage from "./pages/CrossBorderPage.jsx";
import ChatPage from "./pages/ChatPage.jsx";
import { Spinner } from "./components/ui.jsx";

export default function App() {
  const [path, navigate] = useRoute();
  const [fleet, setFleet] = useState(null);
  const [company, setCompany] = useState(null);
  const [policy, setPolicy] = useState(null);
  const [bootError, setBootError] = useState("");
  const [crossBorder, setCrossBorder] = useState({ data: null, loading: false, error: "" });

  useEffect(() => {
    let alive = true;
    Promise.all([api.fleet(), api.company(), api.policy()])
      .then(([f, c, p]) => {
        if (!alive) return;
        setFleet(f);
        setCompany(c);
        setPolicy(p);
      })
      .catch((err) => alive && setBootError(err.message));
    return () => {
      alive = false;
    };
  }, []);

  // The cross-border page fetches its own sourced content (it is large; no reason to
  // load it on every visit to the booking form).
  useEffect(() => {
    if (path !== "/cross-border" || crossBorder.data || crossBorder.loading) return;
    let alive = true;
    setCrossBorder({ data: null, loading: true, error: "" });
    api
      .crossBorder()
      .then((d) => alive && setCrossBorder({ data: d, loading: false, error: "" }))
      .catch((e) => alive && setCrossBorder({ data: null, loading: false, error: e.message }));
    return () => {
      alive = false;
    };
  }, [path]); // eslint-disable-line react-hooks/exhaustive-deps

  const trackRef = new URLSearchParams(window.location.search).get("ref") || "";

  let page;
  // The acknowledgement page is reached from a WhatsApp message and needs nothing this
  // app loads at boot: it must open even if the fleet or policy fetch failed, and even
  // though its route has a token in the path.
  if (path === "/ack" || path.startsWith("/ack/")) {
    page = <AckPage />;
  } else if (path.startsWith("/offer/")) {
    page = <OfferPage />;
  } else if (path.startsWith("/driver/")) {
    page = <DriverProfilePage />;
  } else if (bootError) {
    page = (
      <div className="mx-auto max-w-md px-5 py-24 text-center">
        <h1 className="display text-2xl font-semibold text-bone-50">The booking site is unavailable</h1>
        <p className="mt-2 text-sm text-bone-500">{bootError}</p>
        <button type="button" onClick={() => window.location.reload()} className="btn-gold mt-5">
          Try again
        </button>
      </div>
    );
  } else if (path === "/cross-border") {
    page = <CrossBorderPage {...crossBorder} />;
  } else if (path === "/admin") {
    page = <AdminPage />;
  } else if (path === "/admin/cases") {
    page = <CasesPage />;
  } else if (path === "/admin/results") {
    page = <ResultsPage />;
  } else if (path === "/admin/drivers") {
    page = <DriversPage />;
  } else if (path === "/chat") {
    page = <ChatPage navigate={navigate} company={company} />;
  } else if (!fleet || !company || !policy) {
    page = (
      <div className="flex justify-center py-32">
        <Spinner className="h-7 w-7 text-gold-400" />
      </div>
    );
  } else if (path === "/track") {
    page = <TrackPage initialRef={trackRef} company={company} policy={policy} />;
  } else if (path === "/") {
    page = (
      <HomePage fleet={fleet} policy={policy} company={company} navigate={navigate} />
    );
  } else {
    page = (
      <div className="mx-auto max-w-md px-5 py-24 text-center">
        <p className="eyebrow">404</p>
        <h1 className="display mt-2 text-3xl font-semibold text-bone-50">Page not found</h1>
        <button type="button" onClick={() => navigate("/")} className="btn-gold mt-6">
          Back to booking
        </button>
      </div>
    );
  }

  return (
    <div className="flex min-h-screen flex-col">
      <Header navigate={navigate} path={path} company={company} />
      <main className="flex-1">{page}</main>
      <Footer navigate={navigate} company={company} />
    </div>
  );
}