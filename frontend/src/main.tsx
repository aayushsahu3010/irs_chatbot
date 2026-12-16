import React from "react";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import "./styles.css";

const rootEl = document.getElementById("chat-root");

if (rootEl) {
  const parentOrigin = rootEl.dataset.parent || "";
  createRoot(rootEl).render(
    <React.StrictMode>
      <App parentOrigin={parentOrigin} voiceApproved={rootEl.dataset.voiceApproved === "true"} />
    </React.StrictMode>
  );
}
