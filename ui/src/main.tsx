import { QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { createQueryClient } from "./api/queries";
import { App } from "./App";
import { bootstrapAuth } from "./auth";
import { applyTheme, readStoredTheme } from "./ds/theme";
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
  root.render(
    <StrictMode>
      <QueryClientProvider client={createQueryClient()}>
        <App />
      </QueryClientProvider>
    </StrictMode>,
  );
});
