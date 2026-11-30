"use client";

import { useState } from "react";
import { Eye, EyeOff, RotateCcw } from "lucide-react";
import { Section, Vec3Field, type Vec3 as TextVec3 } from "@/components/ui/controls";
import type { CatalogItem } from "@/lib/objectCatalog";
import { usePartsInfo } from "@/lib/objectParts";
import { IDENTITY_PART, useObjectStore, type PlacedObject, type Vec3 } from "@/store/objects";

/**
 * Vec3 editor that keeps the typed text while focused (so "0." isn't
 * reformatted mid-typing) and commits only complete numbers.
 */
export function DraftVec3({
  id,
  label,
  value,
  unit,
  step,
  format,
  parse = (n) => n,
  onCommit,
}: {
  id: string;
  label: string;
  value: Vec3;
  unit?: string;
  step?: number;
  format: (v: number) => string;
  parse?: (n: number) => number;
  onCommit: (v: Vec3) => void;
}) {
  const [draft, setDraft] = useState<{ id: string; value: TextVec3 } | null>(null);
  const shown: TextVec3 = draft?.id === id ? draft.value : [format(value[0]), format(value[1]), format(value[2])];
  return (
    <div onBlur={() => setDraft(null)}>
      <Vec3Field
        label={label}
        unit={unit}
        step={step}
        value={shown}
        onChange={(v) => {
          setDraft({ id, value: v });
          const n = v.map(Number);
          if (v.every((t) => t.trim() !== "") && n.every(Number.isFinite)) {
            onCommit([parse(n[0]), parse(n[1]), parse(n[2])]);
          }
        }}
      />
    </div>
  );
}

const cm = (v: number) => (v * 100).toFixed(1);
const fromCm = (n: number) => n / 100;
const deg = (v: number) => v.toFixed(0);
const times = (v: number) => v.toFixed(2);
const positiveScale = (n: number) => Math.max(0.01, n);

/** Parts (object_id) of the selected object: visibility, offset, rotation, scale. */
export default function PartsSection({ object, item }: { object: PlacedObject; item: CatalogItem | undefined }) {
  const info = usePartsInfo((s) => (item ? s.byCatalogId[item.id] : undefined));
  const selectedPart = useObjectStore((s) => s.selectedPart);
  const selectPart = useObjectStore((s) => s.selectPart);
  const updatePart = useObjectStore((s) => s.updatePart);
  const resetParts = useObjectStore((s) => s.resetParts);
  if (!info || info.parts.length < 2) return null;

  const part = info.parts.find((p) => p.objectId === selectedPart) ?? null;
  const t = part ? (object.parts[part.objectId] ?? IDENTITY_PART) : null;
  const edited = Object.keys(object.parts).length > 0;
  const name = (id: number) => item?.partNames?.[id] ?? `Part ${id}`;

  return (
    <Section title={`Parts (${info.parts.length})`}>
      <ul className="space-y-0.5">
        {info.parts.map((p) => {
          const active = p.objectId === selectedPart;
          const pt = object.parts[p.objectId] ?? IDENTITY_PART;
          return (
            <li key={p.objectId} className="flex items-center gap-1">
              <button
                type="button"
                onClick={() => selectPart(active ? null : p.objectId)}
                aria-pressed={active}
                className={`flex min-w-0 flex-1 items-center gap-2 rounded-md px-2 py-1 text-left text-xs transition-colors ${
                  active ? "bg-amber-500/15 text-amber-200" : "text-zinc-300 hover:bg-zinc-900"
                } ${pt.visible ? "" : "opacity-50"}`}
              >
                <span className="w-4 text-right font-mono text-[10px] text-zinc-500">{p.objectId}</span>
                <span className="min-w-0 flex-1 truncate">{name(p.objectId)}</span>
                {object.parts[p.objectId] && <span className="size-1.5 rounded-full bg-amber-400" title="Edited" />}
              </button>
              <button
                type="button"
                title={pt.visible ? "Hide part" : "Show part"}
                onClick={() => updatePart(object.id, p.objectId, { visible: !pt.visible })}
                className="rounded p-1 text-zinc-500 hover:text-zinc-200"
              >
                {pt.visible ? <Eye className="size-3.5" aria-hidden /> : <EyeOff className="size-3.5" aria-hidden />}
                <span className="sr-only">{pt.visible ? "Hide" : "Show"}</span>
              </button>
            </li>
          );
        })}
      </ul>

      {part && t && (
        <div className="space-y-2.5 rounded-md border border-amber-500/20 p-2">
          <div className="flex items-center justify-between text-xs text-amber-200">
            {name(part.objectId)}
            <button
              type="button"
              onClick={() => updatePart(object.id, part.objectId, { ...IDENTITY_PART, visible: t.visible })}
              className="flex items-center gap-1 text-[11px] text-zinc-400 hover:text-zinc-200"
            >
              <RotateCcw className="size-3" aria-hidden />
              Reset
            </button>
          </div>
          <DraftVec3
            id={`${object.id}:${part.objectId}:pos`}
            label="Offset"
            unit="cm"
            step={1}
            value={t.position}
            format={cm}
            parse={fromCm}
            onCommit={(position) => updatePart(object.id, part.objectId, { position })}
          />
          <DraftVec3
            id={`${object.id}:${part.objectId}:rot`}
            label="Rotation"
            unit="°"
            step={5}
            value={t.rotation}
            format={deg}
            onCommit={(rotation) => updatePart(object.id, part.objectId, { rotation })}
          />
          <DraftVec3
            id={`${object.id}:${part.objectId}:scale`}
            label="Scale"
            unit="×"
            step={0.05}
            value={t.scale}
            format={times}
            parse={positiveScale}
            onCommit={(scale) => updatePart(object.id, part.objectId, { scale })}
          />
        </div>
      )}

      {edited && (
        <button
          type="button"
          onClick={() => resetParts(object.id)}
          className="flex w-full items-center justify-center gap-1.5 rounded-md bg-zinc-800 px-3 py-1.5 text-xs text-zinc-300 hover:bg-zinc-700"
        >
          <RotateCcw className="size-3.5" aria-hidden />
          Reset all parts
        </button>
      )}
    </Section>
  );
}

export { cm as formatCm, times as formatScale, positiveScale };
