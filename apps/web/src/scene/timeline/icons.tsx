import {
  ArrowLeftRight,
  ArrowRight,
  Bell,
  Circle,
  Minus,
  PawPrint,
  Plus,
  Smartphone,
  User,
  Video,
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
export function MarkIcon({ icon }: { icon: Mark["icon"] }) {
  const Icon = MARKS[icon];
  return <Icon />;
}
export function DeviceIcon({ phone, tint }: { phone: boolean; tint: string }) {
  return phone ? <Smartphone color={`var(${tint})`} /> : <Video color={`var(${tint})`} />;
}
