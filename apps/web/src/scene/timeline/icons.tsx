import {
  ArrowLeftRight,
  ArrowRight,
  Bell,
  Circle,
  Minus,
  PawPrint,
  Plus,
  User,
} from "lucide-react";
import type { Mark } from "./marks";

const MARKS = {
  person: User,
  pet: PawPrint,
  moved: ArrowRight,
  added: Plus,
  removed: Minus,
  changed: ArrowLeftRight,
  alert: Bell,
  other: Circle,
};
export function MarkIcon({ icon, size }: { icon: Mark["icon"]; size?: number }) {
  const Icon = MARKS[icon];
  return <Icon size={size} />;
}
