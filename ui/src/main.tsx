import { QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { createQueryClient } from "./api/queries";
import { App } from "./App";
import { answerPeers, bootstrapAuth } from "./auth";
import { applyTheme, readStoredTheme } from "./ds/theme";
// Geist and Geist Mono are bundled (latin subset, only the weights the design
// uses) so the console never fetches anything from outside 127.0.0.1 (design
// section 8). The OFL licences ship next to the build in public/licenses/.
import "@fontsource/geist/latin-400.css";
import "@fontsource/geist/latin-500.css";
import "@fontsource/geist/latin-600.css";
import "@fontsource/geist-mono/latin-400.css";
import "@fontsource/geist-mono/latin-500.css";
import "./ds/tokens.css";
import "./ds/components.css";
import "./ds/console.css";

const stored = readStoredTheme();
if (stored) applyTheme(stored, false);

const rootEl = document.getElementById("root");
if (!rootEl) throw new Error("#root is missing from index.html");
const root = createRoot(rootEl);

// Exchange the launch token (if any) before the first API read, so queries
// never race the cookie.
void bootstrapAuth().finally(() => {
  answerPeers(); // MAE-179: share this tab's session secret with sibling tabs
  root.render(
    <StrictMode>
      <QueryClientProvider client={createQueryClient()}>
        <App />
      </QueryClientProvider>
    </StrictMode>,
  );
});
