import { useEffect } from "react";

import LeaveDialog from "./components/LeaveDialog.jsx";
import SiteHeader from "./components/SiteHeader.jsx";
import { ANNOUNCER_ID } from "./lib/announce.js";
import { refreshWaiting } from "./lib/waiting.js";
import DocumentPage from "./pages/DocumentPage.jsx";
import DropPage from "./pages/DropPage.jsx";
import NotFoundPage from "./pages/NotFoundPage.jsx";
import PersonPage from "./pages/PersonPage.jsx";
import ProgressPage from "./pages/ProgressPage.jsx";
import { matchRoute, useUrl } from "./router.jsx";

function skipToContent(event) {
  event.preventDefault();
  document.getElementById("main").focus();
}

export default function App() {
  const { pathname } = useUrl();
  const route = matchRoute(pathname);

  useEffect(() => {
    refreshWaiting();
  }, [pathname]);

  return (
    <>
      <a className="skip-link" href="#main" onClick={skipToContent}>
        Skip to content
      </a>
      <SiteHeader routeName={route.name} />
      <main id="main" tabIndex={-1}>
        {route.name === "drop" && <DropPage />}
        {route.name === "person" && <PersonPage />}
        {route.name === "document" && <DocumentPage key={route.id} id={route.id} />}
        {route.name === "progress" && <ProgressPage />}
        {route.name === "not-found" && <NotFoundPage />}
      </main>
      <LeaveDialog />
      <div id={ANNOUNCER_ID} className="visually-hidden" role="status" />
    </>
  );
}
