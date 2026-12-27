import { createRoot } from "react-dom/client";

import { Capture } from "./Capture";
import "./capture.css";

const root = document.getElementById("root");
if (root) createRoot(root).render(<Capture />);
