/**
 * The restoration offer page: the shared offer page (main.ts) with the film hero, a
 * pre-rendered film scrubbed by scroll (lab/film). The poster is the first paint; the player
 * loads after it (lab/boot.ts). The real-time engine (lab/engine) is not loaded here.
 */
import "./main";
import "../lab/engine/story.css";
import { boot } from "../lab/boot";

boot(() => import("../lab/film/player"), { gpu: false });
