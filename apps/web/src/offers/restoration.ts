/**
 * The restoration offer page: the shared offer page (main.ts) with the 3D story hero. The
 * poster is the first paint; the story's 3D chunk loads after it (lab/boot.ts).
 */
import "./main";
import "../lab/engine/story.css";
import { boot } from "../lab/boot";

boot(() => import("../lab/usecases/restorationScene"));
