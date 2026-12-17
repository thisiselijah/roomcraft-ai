"use client";

import { useState, type ReactNode } from "react";
import {
  PanelLeftClose,
  PanelLeftOpen,
  PanelRightClose,
  PanelRightOpen,
  X,
  type LucideIcon,
} from "lucide-react";
import { useIsMobile } from "@/lib/useIsMobile";
import { useMobileSheet } from "@/store/mobileSheet";

export type DockTab = {
  id: string;
  label: string;
  icon: LucideIcon;
  content: ReactNode;
};

type Props = {
  side: "left" | "right";
  tabs: DockTab[];
  /** Tailwind width class for the open panel, e.g. "w-72". Must be a literal. */
  widthClass?: string;
  defaultOpen?: boolean;
  ariaLabel: string;
};

/**
 * An always-visible icon rail plus a collapsible panel, docked to one side.
 * Clicking the active tab's icon (or a collapse button) hides the panel.
 * On phones both rails join into a tab bar at the bottom, and the panel is a
 * sheet over the room: from the bottom when upright, from the side when
 * sideways. One sheet at a time, closed at first.
 * All tab contents stay mounted so their state (e.g. a chat draft) survives
 * switching tabs or collapsing.
 */
export default function DockPanel({
  side,
  tabs,
  widthClass = "w-72",
  defaultOpen = true,
  ariaLabel,
}: Props) {
  const isMobile = useIsMobile();
  const [dockOpen, setDockOpen] = useState(defaultOpen);
  const sheet = useMobileSheet((s) => s.sheet);
  const setSheet = useMobileSheet((s) => s.setSheet);
  const open = isMobile ? sheet === side : dockOpen;
  const setOpen = (value: boolean) => (isMobile ? setSheet(value ? side : null) : setDockOpen(value));
  const [tabId, setTabId] = useState(tabs[0].id);
  const panelId = `${side}-dock-panel`;
  const isLeft = side === "left";

  const onTabClick = (id: string) => {
    if (open && id === tabId) {
      setOpen(false);
    } else {
      setTabId(id);
      setOpen(true);
    }
  };

  const current = tabs.find((t) => t.id === tabId) ?? tabs[0];
  const CollapseIcon = isLeft ? PanelLeftClose : PanelRightClose;
  const ExpandIcon = isLeft ? PanelLeftOpen : PanelRightOpen;

  return (
    <aside
      aria-label={ariaLabel}
      className={`relative flex h-full shrink-0 text-zinc-200 ${
        isLeft ? "mobile:left-0" : "flex-row-reverse mobile:right-0"
      } mobile:absolute mobile:bottom-0 mobile:h-(--tab-bar) mobile:w-1/2`}
    >
      <nav
        aria-label={`${ariaLabel} tabs`}
        className={`z-30 flex w-12 flex-col items-center gap-1 border-zinc-800 bg-zinc-950 py-3 ${
          isLeft ? "border-r" : "border-l"
        } mobile:w-full mobile:flex-row mobile:items-start mobile:border-x-0 mobile:border-t mobile:px-1 mobile:py-1`}
      >
        {tabs.map(({ id, label, icon: Icon }) => {
          const active = open && id === tabId;
          return (
            <button
              key={id}
              type="button"
              onClick={() => onTabClick(id)}
              aria-pressed={active}
              aria-controls={panelId}
              title={label}
              className={`flex size-9 items-center justify-center rounded-md transition-colors mobile:h-12 mobile:w-auto mobile:min-w-0 mobile:flex-1 mobile:flex-col mobile:gap-1 ${
                active
                  ? "bg-indigo-500/15 text-indigo-400"
                  : "text-zinc-500 hover:bg-zinc-800 hover:text-zinc-200"
              }`}
            >
              <Icon className="size-5" aria-hidden />
              <span className="sr-only mobile:not-sr-only mobile:text-[11px] mobile:leading-none">{label}</span>
            </button>
          );
        })}
        <button
          type="button"
          onClick={() => setOpen(!open)}
          aria-expanded={open}
          aria-controls={panelId}
          title={open ? "Collapse panel" : "Expand panel"}
          className="mt-auto flex size-9 mobile:hidden items-center justify-center rounded-md text-zinc-500 transition-colors hover:bg-zinc-800 hover:text-zinc-200"
        >
          {open ? <CollapseIcon className="size-5" aria-hidden /> : <ExpandIcon className="size-5" aria-hidden />}
          <span className="sr-only">{open ? "Collapse panel" : "Expand panel"}</span>
        </button>
      </nav>

      <div
        id={panelId}
        inert={!open}
        className={`z-20 h-full overflow-hidden border-zinc-800 bg-zinc-950 transition-[width] duration-200 ease-out ${
          open ? `${widthClass} ${isLeft ? "border-r" : "border-l"}` : "w-0"
        } ${
          // Until the browser knows it is a phone, the server-rendered open dock stays hidden there.
          isMobile && open ? "" : "mobile:hidden"
        } mobile:fixed mobile:inset-x-0 mobile:bottom-(--tab-bar) mobile:h-[55dvh] mobile:w-full mobile:rounded-t-xl mobile:border-x-0 mobile:border-t mobile:landscape:top-0 mobile:landscape:h-auto mobile:landscape:w-80 mobile:landscape:rounded-none ${
          isLeft ? "mobile:landscape:right-auto mobile:landscape:border-r" : "mobile:landscape:left-auto mobile:landscape:border-l"
        }`}
      >
        <div className={`flex h-full flex-col ${widthClass} mobile:w-full`}>
          <header className="flex h-12 shrink-0 items-center justify-between border-b border-zinc-800 px-4">
            <h2 className="text-sm font-semibold text-zinc-100">{current.label}</h2>
            <button
              type="button"
              onClick={() => setOpen(false)}
              title="Collapse panel"
              className="flex size-7 mobile:size-10 items-center justify-center rounded-md text-zinc-500 transition-colors hover:bg-zinc-800 hover:text-zinc-200"
            >
              <CollapseIcon className="size-4 mobile:hidden" aria-hidden />
              <X className="hidden size-5 mobile:block" aria-hidden />
              <span className="sr-only">Collapse panel</span>
            </button>
          </header>
          {tabs.map((t) => (
            <div key={t.id} hidden={t.id !== current.id} className="min-h-0 flex-1 overflow-y-auto">
              {t.content}
            </div>
          ))}
        </div>
      </div>
    </aside>
  );
}
