import React from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import "./styles.css";

const rootEl = document.getElementById("chat-root");

if (rootEl) {
  const parentOrigin = rootEl.dataset.parent || "";
  const isEmbedded = rootEl.dataset.embedded === "true";
  createRoot(rootEl).render(
    <React.StrictMode>
      <App parentOrigin={parentOrigin} isEmbedded={isEmbedded} />
    </React.StrictMode>
  );
}
