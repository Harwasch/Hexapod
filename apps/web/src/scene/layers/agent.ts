import { Group } from "three";
import type { Factory } from "./layer";
export const agent: Factory = () => ({ group: new Group() });
