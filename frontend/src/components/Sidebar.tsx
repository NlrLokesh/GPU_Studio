import {
  Bell,
  FolderKey,
  Gauge,
  HardDrive,
  Layers,
  Plug,
  Radar,
  Zap,
} from "lucide-react";
import type { ComponentType } from "react";
import type { PageId, UiMode } from "../types/api";

interface SidebarProps {
  activePage: PageId;
  uiMode: UiMode;
  unackedAlertCount: number;
  activeProvidersCount: number;
  onSelectPage: (page: PageId) => void;
}

interface NavItem {
  id: PageId;
  label: string;
  subtitle: string;
  icon: ComponentType<{ className?: string }>;
}

const SIMPLE_NAV_ITEMS: NavItem[] = [
  {
    id: "overview",
    label: "Home & Live Status",
    subtitle: "What's Running Right Now",
    icon: Gauge,
  },
  {
    id: "providers",
    label: "Free GPU Accounts",
    subtitle: "Connect, Test & Pause",
    icon: Radar,
  },
  {
    id: "projects",
    label: "My Websites & Apps",
    subtitle: "Add Apps & Copy Prompts",
    icon: FolderKey,
  },
  {
    id: "mcp",
    label: "Connect Antigravity",
    subtitle: "1-Click Connect or Pause",
    icon: Plug,
  },
  {
    id: "chaos",
    label: "Run & Test Failover",
    subtitle: "Try Safe Safety Checks",
    icon: Zap,
  },
  {
    id: "batch",
    label: "Batch & Blender Jobs",
    subtitle: "Multi-Frame & Training",
    icon: Layers,
  },
  {
    id: "vault",
    label: "File Storage",
    subtitle: "Saved Models & Cleanup",
    icon: HardDrive,
  },
  {
    id: "alerts",
    label: "Alerts & Safety Log",
    subtitle: "Notifications & History",
    icon: Bell,
  },
];

const ENGINEER_NAV_ITEMS: NavItem[] = [
  {
    id: "overview",
    label: "Cluster Command",
    subtitle: "Virtual GPU Pool & Quotas",
    icon: Gauge,
  },
  {
    id: "providers",
    label: "Provider Radar",
    subtitle: "Limits, Breakers & Watchlist",
    icon: Radar,
  },
  {
    id: "projects",
    label: "Projects & Keys",
    subtitle: "SHA-256 Vault & 5-Line SDKs",
    icon: FolderKey,
  },
  {
    id: "chaos",
    label: "Playground & Chaos",
    subtitle: "Live Routing & Fault Tests",
    icon: Zap,
  },
  {
    id: "batch",
    label: "Batch & Lane B",
    subtitle: "Blender Fan-Out, Kaggle, Colab",
    icon: Layers,
  },
  {
    id: "vault",
    label: "Artifact Vault",
    subtitle: "CAS, B2 Private, R2 Caps",
    icon: HardDrive,
  },
  {
    id: "mcp",
    label: "Antigravity MCP",
    subtitle: "Stdio Config & Self-Test",
    icon: Plug,
  },
  {
    id: "alerts",
    label: "Alerts & Audit",
    subtitle: "Watchdog, Toasts & Logs",
    icon: Bell,
  },
];

export function Sidebar({
  activePage,
  uiMode,
  unackedAlertCount,
  activeProvidersCount,
  onSelectPage,
}: SidebarProps) {
  const isSimple = uiMode === "simple";
  const navItems = isSimple ? SIMPLE_NAV_ITEMS : ENGINEER_NAV_ITEMS;

  return (
    <aside className="w-full shrink-0 border-b border-slate-800/80 bg-[#080d14]/85 lg:w-64 lg:border-b-0 lg:border-r">
      <nav
        aria-label="Primary Control Plane Navigation"
        className="flex gap-1.5 overflow-x-auto p-3 lg:sticky lg:top-[65px] lg:flex-col lg:overflow-visible"
      >
        <div className="mb-1 hidden px-2.5 pt-1 text-[10px] font-semibold uppercase tracking-widest text-slate-500 lg:block">
          {isSimple ? "Menu" : "Control Plane (8 Modules)"}
        </div>
        {navItems.map((item) => {
          const Icon = item.icon;
          const active = activePage === item.id;
          return (
            <button
              key={item.id}
              type="button"
              data-testid={`nav-${item.id}`}
              onClick={() => onSelectPage(item.id)}
              className={`group flex shrink-0 items-center justify-between gap-2.5 rounded-xl border px-3 py-2.5 text-left transition ${
                active
                  ? "border-emerald-500/45 bg-emerald-500/12 text-emerald-100 shadow-[0_0_20px_rgba(16,185,129,0.12)]"
                  : "border-transparent bg-transparent text-slate-300 hover:border-slate-800 hover:bg-slate-900/70 hover:text-slate-100"
              }`}
            >
              <div className="flex items-center gap-2.5">
                <Icon
                  className={`h-4 w-4 shrink-0 ${
                    active ? "text-emerald-400" : "text-slate-400 group-hover:text-emerald-300"
                  }`}
                />
                <div className="min-w-0">
                  <div className="truncate text-xs font-semibold">{item.label}</div>
                  <div className="hidden truncate text-[10px] text-slate-400 lg:block">
                    {item.subtitle}
                  </div>
                </div>
              </div>

              {item.id === "alerts" && unackedAlertCount > 0 && (
                <span
                  data-testid="unacked-alert-badge"
                  className="inline-flex h-5 min-w-5 items-center justify-center rounded-full bg-rose-500 px-1.5 text-[10px] font-bold text-white tabular-mono"
                >
                  {unackedAlertCount}
                </span>
              )}

              {item.id === "providers" && (
                <span className="hidden rounded-md border border-slate-700/80 bg-slate-900/90 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-300 tabular-mono lg:inline-flex">
                  {activeProvidersCount}
                </span>
              )}
            </button>
          );
        })}
      </nav>
    </aside>
  );
}
