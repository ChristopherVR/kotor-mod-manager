import type { LucideIcon } from "lucide-react";
import { cn } from "@/lib/utils";

interface NavItemProps {
  icon: LucideIcon;
  label: string;
  active?: boolean;
  onClick: () => void;
  trailing?: React.ReactNode;
}

export function NavItem({ icon: Icon, label, active, onClick, trailing }: NavItemProps) {
  return (
    <button
      type="button"
      aria-current={active ? "page" : undefined}
      onClick={onClick}
      className={cn(
        "nav-item flex w-full shrink-0 items-center gap-3 px-5 py-3 text-sm font-medium transition-colors",
        active
          ? "text-primary"
          : "text-sidebar-foreground hover:bg-accent/50 hover:text-foreground"
      )}
    >
      <Icon aria-hidden="true" className="size-[18px] shrink-0" strokeWidth={1.7} />
      <span className="flex-1 truncate text-left">{label}</span>
      {trailing}
    </button>
  );
}
