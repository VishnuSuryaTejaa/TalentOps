import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App.jsx";
import { TICKETS } from "./data.js";
import "./styles.css";

createRoot(document.getElementById("root")).render(
  <StrictMode>
    <App initialTickets={TICKETS} />
  </StrictMode>,
);
