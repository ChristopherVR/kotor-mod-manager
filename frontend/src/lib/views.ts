import { Layers, Library, ShieldAlert, ScrollText, Settings, type LucideIcon } from "lucide-react";

export type ViewId = "builds" | "library" | "conflicts" | "activity" | "settings";

export interface NavMeta {
  id: ViewId;
  labelKey: string;
  icon: LucideIcon;
}

export const NAV_ITEMS: NavMeta[] = [
  { id: "builds", icon: Layers, labelKey: "nav.builds" },
  { id: "library", icon: Library, labelKey: "nav.library" },
  { id: "conflicts", icon: ShieldAlert, labelKey: "nav.conflicts" },
  { id: "activity", icon: ScrollText, labelKey: "nav.activity" },
  { id: "settings", icon: Settings, labelKey: "nav.settings" },
];
