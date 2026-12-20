import { Group } from "three";
import type { Factory } from "./layer";
export const live: Factory = () => ({ group: new Group() });
