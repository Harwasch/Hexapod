import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import "./styles/app.css";

import { App } from "./App";

import { startErrorReporting } from "@/lib/errorReport";

startErrorReporting();

const container = document.getElementById("root");
if (!container) throw new Error("#root element missing");

createRoot(container).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
