/**
 * Work plans by key: what a scenario's `plan` names. One today (the hillside broom pass,
 * world/plan.ts); a new use case adds its own generator here.
 */
import { makePlan, type Plan } from "../world/plan";
import type { Scenario } from "./scenario";

export const plans: Record<Scenario["plan"], () => Plan> = {
  "hillside-broom": makePlan,
};
