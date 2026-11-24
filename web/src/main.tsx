import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import App from "./App";
import "@fontsource-variable/bricolage-grotesque";
import "@fontsource/literata/400.css";
import "@fontsource/literata/600.css";
import "@fontsource/caveat/600.css";
import "./styles/tokens.css";
import "./styles/app.css";

// The server set its cookie from ?key=; drop it from the address bar so it isn't bookmarked or shared.
const url = new URL(window.location.href);
if (url.searchParams.has("key")) {
  url.searchParams.delete("key");
  history.replaceState(null, "", url.pathname + url.search + url.hash);
}

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <BrowserRouter future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <App />
    </BrowserRouter>
  </StrictMode>,
);
