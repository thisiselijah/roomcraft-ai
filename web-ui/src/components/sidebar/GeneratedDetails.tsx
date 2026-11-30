"use client";

import { useState, type ReactNode } from "react";
import { Download, Loader2, Ruler } from "lucide-react";
import { fileUrl, useGeneratedFurniture, type GeneratedItem } from "@/store/generatedFurniture";
import { NumberField } from "@/components/ui/controls";

/** What Module B produced for one generated item, plus size calibration. */
export default function GeneratedDetails({ item }: { item: GeneratedItem }) {
  if (item.status !== "succeeded") {
    return item.status === "failed" ? (
      <Box>
        <p className="text-xs leading-5 whitespace-pre-wrap text-rose-300">{item.error ?? "Generation failed."}</p>
      </Box>
    ) : null;
  }
  const size = item.aabb_min && item.aabb_max ? item.aabb_max.map((v, i) => v - item.aabb_min![i]) : null;
  const images = [
    { label: "Photo", path: item.image },
    item.input_used && { label: "Prepared", path: item.input_used },
    item.segmentation_preview && {
      label: item.method === "multi" ? "YOLO11 masks" : "SF3D input",
      path: item.segmentation_preview,
    },
    item.preview && { label: "Point cloud", path: item.preview },
  ].filter(Boolean) as { label: string; path: string }[];

  return (
    <Box>
      <div className="grid grid-cols-3 gap-1.5">
        {images.map((im) => (
          <a key={im.path} href={fileUrl(item, im.path)} target="_blank" rel="noreferrer" className="block">
            {/* Service images; next/image would only re-proxy them. */}
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={fileUrl(item, im.path)} alt={im.label} className="aspect-square w-full rounded bg-white object-contain" />
            <span className="mt-0.5 block truncate text-center text-[10px] text-zinc-500">{im.label}</span>
          </a>
        ))}
      </div>

      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-[11px] leading-4">
        <dt className="text-zinc-500">Method</dt>
        <dd className="text-zinc-300">
          {{ parametric: "Hard-surface template", sf3d: "Stable Fast 3D", multi: "YOLO11 + SF3D" }[item.method]}
          {item.device && <span className="text-zinc-500"> · {item.device}</span>}
        </dd>
        {item.selected_type && (
          <>
            <dt className="text-zinc-500">Template</dt>
            <dd className="text-zinc-300">
              {item.selected_type.replace(/_/g, " ")}
              {item.requested_type === "auto" && item.selection_confidence !== null && (
                <span className="text-zinc-500">
                  {" "}
                  · auto, {item.selection_confidence.toFixed(2)}: {item.selection_explanation}
                </span>
              )}
            </dd>
          </>
        )}
        <dt className="text-zinc-500">Points</dt>
        <dd className="font-mono text-zinc-300">
          {item.point_count?.toLocaleString() ?? "?"}
          {size && (
            <span className="text-zinc-500">
              {" "}
              · {size.map((v) => (item.metric ? `${Math.round(v * 100)}` : v.toFixed(2))).join(" × ")}
              {item.metric ? " cm" : " (normalized)"}
            </span>
          )}
        </dd>
      </dl>

      {item.parts.length > 0 && (
        <div>
          <div className="mb-1 text-[11px] text-zinc-500">
            {item.parts.length} part{item.parts.length > 1 ? "s" : ""} (object_id)
          </div>
          <ul className="space-y-0.5 text-[11px]">
            {item.parts.map((p) => (
              <PartRow key={p.object_id} item={item} part={p} />
            ))}
          </ul>
        </div>
      )}

      {item.method === "sf3d" && !item.metric && <Calibrate item={item} />}

      {item.warnings.length > 0 && (
        <ul className="list-disc space-y-0.5 pl-4 text-[11px] leading-4 text-amber-300/80">
          {item.warnings.map((w) => (
            <li key={w}>{w}</li>
          ))}
        </ul>
      )}

      <div className="flex flex-wrap gap-1.5">
        {[
          item.ply && { label: "PLY", path: item.ply },
          item.glb && { label: "GLB", path: item.glb },
          item.manifest && { label: "scene_manifest.json", path: item.manifest },
        ]
          .filter(Boolean)
          .map((f) => {
            const file = f as { label: string; path: string };
            return (
              <a
                key={file.path}
                href={fileUrl(item, file.path)}
                download
                className="flex items-center gap-1 rounded bg-zinc-800 px-2 py-1 text-[11px] text-zinc-300 hover:bg-zinc-700"
              >
                <Download className="size-3" aria-hidden />
                {file.label}
              </a>
            );
          })}
      </div>
    </Box>
  );
}

function Box({ children }: { children: ReactNode }) {
  return <div className="space-y-2.5 border-b border-zinc-800 bg-zinc-900/40 px-4 py-3">{children}</div>;
}

function PartRow({ item, part }: { item: GeneratedItem; part: GeneratedItem["parts"][number] }) {
  const [open, setOpen] = useState(false);
  const size = part.size?.map((v) => (part.metric ? Math.round(v * 100) : v.toFixed(2))).join("×");
  return (
    <li>
      <div className="flex items-center gap-2">
        <span className="w-5 text-right font-mono text-zinc-500">{part.object_id}</span>
        <span className="min-w-0 flex-1 truncate text-zinc-300">
          {part.name}
          {part.confidence !== null && <span className="text-zinc-500"> · {part.confidence.toFixed(2)}</span>}
        </span>
        <span className="font-mono text-zinc-500">{size}</span>
        {item.method === "multi" && !part.metric && (
          <button type="button" onClick={() => setOpen((v) => !v)} title="Calibrate size" className="text-amber-300 hover:text-amber-200">
            <Ruler className="size-3.5" aria-hidden />
          </button>
        )}
      </div>
      {open && <Calibrate item={item} objectId={part.object_id} onDone={() => setOpen(false)} />}
    </li>
  );
}

/** convert_mesh_to_pointcloud.py --dimensions-m on the stored GLB. */
function Calibrate({ item, objectId, onDone }: { item: GeneratedItem; objectId?: number; onDone?: () => void }) {
  const calibrate = useGeneratedFurniture((s) => s.calibrate);
  const [size, setSize] = useState({ w: "", h: "", d: "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const cm = [size.w, size.h, size.d].map(Number);
  const valid = [size.w, size.h, size.d].every((v) => v.trim() !== "") && cm.every((v) => v > 0 && v <= 1000);

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      await calibrate(item.id, [cm[0] / 100, cm[1] / 100, cm[2] / 100], objectId);
      onDone?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mt-1.5 space-y-1.5 rounded-md border border-amber-500/30 bg-amber-500/5 p-2">
      <p className="text-[11px] leading-4 text-amber-200">Real size (cm) to scale the normalized result before placing it:</p>
      <div className="grid grid-cols-3 gap-1.5">
        <NumberField label="W" value={size.w} unit="cm" step={1} onChange={(w) => setSize((s) => ({ ...s, w }))} />
        <NumberField label="H" value={size.h} unit="cm" step={1} onChange={(h) => setSize((s) => ({ ...s, h }))} />
        <NumberField label="D" value={size.d} unit="cm" step={1} onChange={(d) => setSize((s) => ({ ...s, d }))} />
      </div>
      {error && <p className="text-[11px] text-rose-400">{error}</p>}
      <button
        type="button"
        disabled={!valid || busy}
        onClick={submit}
        className="flex w-full items-center justify-center gap-1.5 rounded bg-amber-500/80 px-2 py-1 text-xs font-medium text-zinc-950 hover:bg-amber-400 disabled:bg-zinc-800 disabled:text-zinc-500"
      >
        {busy && <Loader2 className="size-3.5 animate-spin" aria-hidden />}
        Calibrate
      </button>
    </div>
  );
}
