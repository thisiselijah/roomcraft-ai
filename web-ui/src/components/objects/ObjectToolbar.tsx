"use client";

import { useEffect, useRef } from "react";
import { ArrowDown, ArrowDownToLine, ArrowUp, RotateCcw, RotateCw, Trash2, type LucideIcon } from "lucide-react";
import { liftObject, turnObject } from "@/lib/adjustObject";
import { useObjectStore } from "@/store/objects";

const HOLD_DELAY_MS = 350;
const HOLD_STEP_MS = 40;

/** Turning and raising the selected object: dragging only slides it over the floor. */
export default function ObjectToolbar() {
  const object = useObjectStore((s) => s.objects.find((o) => o.id === s.selectedId));
  const remove = useObjectStore((s) => s.remove);
  if (!object || object.locked) return null;
  const { id } = object;
  return (
    // Beside the help button; keyed so that a held button stops with its object.
    <div
      key={id}
      role="toolbar"
      aria-label="調整選取的家具"
      className="absolute bottom-3 left-1/2 flex -translate-x-1/2 gap-0.5 rounded-xl border border-zinc-700 bg-zinc-950/90 p-1 shadow-lg select-none"
    >
      <HoldButton icon={RotateCcw} label="左轉" onStep={(held) => turnObject(id, held ? 2 : 15)} />
      <HoldButton icon={RotateCw} label="右轉" onStep={(held) => turnObject(id, held ? -2 : -15)} />
      <HoldButton icon={ArrowUp} label="升高" onStep={(held) => liftObject(id, held ? 0.015 : 0.05)} />
      <HoldButton icon={ArrowDown} label="降低" onStep={(held) => liftObject(id, held ? -0.015 : -0.05)} />
      <HoldButton icon={ArrowDownToLine} label="落地" onStep={(held) => !held && liftObject(id, -Infinity)} />
      <HoldButton icon={Trash2} label="刪除" danger onStep={(held) => !held && remove(id)} />
    </div>
  );
}

/** One step when pressed, then small steps for as long as it is held. */
function HoldButton({
  icon: Icon,
  label,
  danger,
  onStep,
}: {
  icon: LucideIcon;
  label: string;
  danger?: boolean;
  onStep: (held: boolean) => void;
}) {
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const stop = () => clearTimeout(timer.current);
  useEffect(() => () => clearTimeout(timer.current), []);
  const repeat = () => {
    onStep(true);
    timer.current = setTimeout(repeat, HOLD_STEP_MS);
  };
  return (
    <button
      type="button"
      onMouseDown={(e) => e.preventDefault()} // keeps Space for the camera
      onPointerDown={(e) => {
        if (danger || e.button !== 0) return; // deleting waits for a full click
        stop();
        onStep(false);
        timer.current = setTimeout(repeat, HOLD_DELAY_MS);
      }}
      onPointerUp={stop}
      onPointerLeave={stop}
      onPointerCancel={stop}
      onContextMenu={(e) => e.preventDefault()} // a long press on a phone
      onClick={(e) => {
        // detail 0: pressed with the keyboard, which has no pointer events.
        if (danger || e.detail === 0) onStep(false);
      }}
      className={`flex w-11 touch-none flex-col items-center gap-0.5 rounded-lg py-1.5 text-[11px] text-zinc-300 transition-colors active:bg-indigo-500/40 ${
        danger ? "hover:text-red-400" : "hover:bg-zinc-800 hover:text-white"
      }`}
    >
      <Icon className="size-5" aria-hidden />
      {label}
    </button>
  );
}
