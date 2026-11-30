"use client";

import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { ImagePlus, Loader2, Wand2, X } from "lucide-react";
import { OBJECT_CATEGORIES, type ObjectCategory } from "@/lib/objectCatalog";
import { useGeneratedFurniture, type Classification } from "@/store/generatedFurniture";
import { NumberField, Segmented } from "@/components/ui/controls";

// Photo -> point cloud via the Module B service: hard-surface templates, SF3D
// for one curved object, or YOLO11 + SF3D for several objects in one photo.

const FALLBACK_TYPES = ["auto", "bed", "wardrobe", "shelf", "table", "desk", "chair", "bookshelf",
  "open_shelf", "drawer_cabinet", "cabinet", "tv_stand", "nightstand"];
const METHODS = ["Template", "SF3D", "Multi"] as const;
type MethodLabel = (typeof METHODS)[number];
const REMESH = ["none", "triangle", "quad"] as const;

const fieldClass =
  "h-8 w-full rounded-md border border-zinc-800 bg-zinc-900 px-2 text-xs text-zinc-100 focus:border-indigo-500 focus:outline-none";

type Size = { w: string; h: string; d: string };
const EMPTY: Size = { w: "", h: "", d: "" };

/** Meters from a cm size, null when empty, undefined when partly filled or invalid. */
function meters(s: Size): [number, number, number] | null | undefined {
  const raw = [s.w, s.h, s.d];
  if (raw.every((v) => v.trim() === "")) return null;
  const n = raw.map(Number);
  if (raw.some((v) => v.trim() === "") || !n.every((v) => v > 0 && v <= 1000)) return undefined;
  return [n[0] / 100, n[1] / 100, n[2] / 100];
}

function SizeFields({
  label,
  value,
  onChange,
  hint,
  names = ["W", "H", "D"],
}: {
  label: string;
  value: Size;
  onChange: (s: Size) => void;
  hint?: ReactNode;
  names?: [string, string, string];
}) {
  return (
    <div>
      <div className="mb-1 text-xs text-zinc-400">
        {label}
        {hint && <span className="text-zinc-500"> · {hint}</span>}
      </div>
      <div className="grid grid-cols-3 gap-1.5">
        <NumberField label={names[0]} value={value.w} unit="cm" step={1} onChange={(w) => onChange({ ...value, w })} />
        <NumberField label={names[1]} value={value.h} unit="cm" step={1} onChange={(h) => onChange({ ...value, h })} />
        <NumberField label={names[2]} value={value.d} unit="cm" step={1} onChange={(d) => onChange({ ...value, d })} />
      </div>
    </div>
  );
}

function Labeled({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="block text-xs text-zinc-400">
      {label}
      <div className="mt-1">{children}</div>
    </label>
  );
}

/** A labeled number input; an empty field means the default. */
function Num({
  label,
  value,
  onChange,
  step = 1,
  placeholder,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
  step?: number;
  placeholder?: string;
}) {
  return (
    <Labeled label={label}>
      <input
        type="number"
        inputMode="decimal"
        step={step}
        value={value}
        placeholder={placeholder}
        onChange={(e) => onChange(e.target.value)}
        className={`${fieldClass} font-mono [appearance:textfield] [&::-webkit-inner-spin-button]:appearance-none`}
      />
    </Labeled>
  );
}

function Advanced({ children }: { children: ReactNode }) {
  return (
    <details className="text-xs text-zinc-400">
      <summary className="cursor-pointer hover:text-zinc-200">Advanced</summary>
      <div className="mt-2 space-y-2">{children}</div>
    </details>
  );
}

export default function GenerateForm({ onClose, onQueued }: { onClose: () => void; onQueued: (id: string) => void }) {
  const service = useGeneratedFurniture((s) => s.service);
  const serviceTypes = useGeneratedFurniture((s) => s.types);
  const sf3d = useGeneratedFurniture((s) => s.sf3d);
  const multi = useGeneratedFurniture((s) => s.multi);
  const generate = useGeneratedFurniture((s) => s.generate);
  const classify = useGeneratedFurniture((s) => s.classify);
  const types = serviceTypes.length ? serviceTypes : FALLBACK_TYPES;

  const [method, setMethod] = useState<MethodLabel>("Template");
  const [photo, setPhoto] = useState<{ file: File; url: string } | null>(null);
  const file = photo?.file ?? null;
  const [name, setName] = useState("");
  const [type, setType] = useState("auto");
  const [category, setCategory] = useState<ObjectCategory>("Decor");
  const [size, setSize] = useState<Size>(EMPTY);
  const [points, setPoints] = useState("");
  // Template
  const [counts, setCounts] = useState({ shelves: "4", drawers: "3", doors: "2" });
  const [mattress, setMattress] = useState<Size>(EMPTY);
  const [drawerOpen, setDrawerOpen] = useState("35");
  const [classification, setClassification] = useState<Classification | null>(null);
  const [classifying, setClassifying] = useState(false);
  // SF3D
  const [texture, setTexture] = useState("1024");
  const [foreground, setForeground] = useState("0.85");
  const [remesh, setRemesh] = useState<(typeof REMESH)[number]>("none");
  const [targetVertices, setTargetVertices] = useState("");
  const [prepareRgba, setPrepareRgba] = useState(false);
  // Multi
  const [tableSize, setTableSize] = useState<Size>(EMPTY);
  const [chairSize, setChairSize] = useState<Size>(EMPTY);
  const [confidence, setConfidence] = useState("0.15");
  const [reuse, setReuse] = useState(true);

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(
    () => () => {
      if (photo) URL.revokeObjectURL(photo.url);
    },
    [photo],
  );
  const choosePhoto = (f: File | null) => {
    setClassification(null);
    setPhoto(f ? { file: f, url: URL.createObjectURL(f) } : null);
  };

  const route = method === "SF3D" ? sf3d : method === "Multi" ? multi : null;
  const routeReady = method === "Template" || !!route?.available;
  const sizeM = meters(size);
  const mattressM = meters(mattress);
  const tableM = meters(tableSize);
  const chairM = meters(chairSize);
  const pointsN = points.trim() === "" ? undefined : Number(points);
  const pointsOk = pointsN === undefined || (Number.isInteger(pointsN) && pointsN >= 1000 && pointsN <= 500_000);
  const sizesOk =
    method === "Template"
      ? !!sizeM && mattressM !== undefined
      : method === "SF3D"
        ? sizeM !== undefined
        : tableM !== undefined && chairM !== undefined;
  const canSubmit = !!file && sizesOk && pointsOk && routeReady && !submitting && service !== "offline";

  const onSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!canSubmit || !file) return;
    setSubmitting(true);
    setError(null);
    try {
      const common = { image: file, name, points: pointsN };
      const item = await generate(
        method === "Template"
          ? {
              ...common,
              method: "parametric",
              type,
              size: sizeM!,
              shelfCount: Number(counts.shelves) || 0,
              drawerCount: Number(counts.drawers) || 0,
              doorCount: Number(counts.doors) || 0,
              mattress: mattressM,
              drawerOpen: Number(drawerOpen) / 100,
            }
          : method === "SF3D"
            ? {
                ...common,
                method: "sf3d",
                category,
                size: sizeM ?? null,
                textureResolution: Number(texture),
                foregroundRatio: Number(foreground),
                remesh,
                targetVertexCount: targetVertices.trim() === "" ? -1 : Number(targetVertices),
                prepareRgba,
              }
            : {
                ...common,
                method: "multi",
                category,
                tableSize: tableM,
                chairSize: chairM,
                confidence: Number(confidence),
                reusePrototypes: reuse,
              },
      );
      onQueued(item.id);
      choosePhoto(null);
      setName("");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSubmitting(false);
    }
  };

  const checkType = async () => {
    if (!file || !sizeM) return;
    setClassifying(true);
    setError(null);
    try {
      setClassification(await classify(file, sizeM, "auto"));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setClassifying(false);
    }
  };

  return (
    <form onSubmit={onSubmit} className="space-y-3 border-b border-zinc-800 bg-zinc-900/40 px-4 py-4">
      <div className="flex items-center justify-between">
        <h3 className="text-[11px] font-semibold tracking-wider text-zinc-500 uppercase">Generate from photo</h3>
        <button type="button" onClick={onClose} className="rounded p-0.5 text-zinc-500 hover:text-zinc-200" aria-label="Close generator">
          <X className="size-4" aria-hidden />
        </button>
      </div>

      {service === "offline" && (
        <p className="rounded-md border border-amber-500/30 bg-amber-500/10 px-2.5 py-2 text-xs leading-5 text-amber-200">
          Module B service is offline. Start it with <code className="font-mono text-[11px]">scripts/dev.sh</code>.
        </p>
      )}

      <div className="space-y-1.5">
        <Segmented label="Method" value={method} options={METHODS} onChange={setMethod} />
        {method !== "Template" && !route && service === "online" && (
          <p className="rounded-md border border-amber-500/30 bg-amber-500/10 px-2.5 py-2 text-[11px] leading-4 text-amber-200">
            This Module B service doesn&apos;t support {method} yet; restart it (scripts/dev.sh).
          </p>
        )}
        {route && !route.available && (
          <p className="rounded-md border border-amber-500/30 bg-amber-500/10 px-2.5 py-2 text-[11px] leading-4 text-amber-200">
            {method} unavailable: {route.reason}
          </p>
        )}
      </div>

      <label className="flex cursor-pointer items-center gap-3 rounded-md border border-dashed border-zinc-700 p-2 hover:border-zinc-500">
        <span className="relative flex size-14 shrink-0 items-center justify-center overflow-hidden rounded bg-zinc-900">
          {photo ? (
            // Object URL preview; next/image can't optimize blob: URLs anyway.
            // eslint-disable-next-line @next/next/no-img-element
            <img src={photo.url} alt="" className="size-full object-cover" />
          ) : (
            <ImagePlus className="size-5 text-zinc-500" aria-hidden />
          )}
        </span>
        <span className="min-w-0 text-xs text-zinc-400">
          <span className="block truncate text-zinc-200">{file ? file.name : "Choose a photo"}</span>
          PNG, JPEG or WebP
        </span>
        <input
          type="file"
          accept="image/png,image/jpeg,image/webp"
          className="sr-only"
          onChange={(e) => {
            choosePhoto(e.target.files?.[0] ?? null);
            e.target.value = ""; // allow choosing the same file again
          }}
        />
      </label>

      <div className="grid grid-cols-2 gap-2">
        <Labeled label="Name">
          <input value={name} onChange={(e) => setName(e.target.value)} placeholder="optional" maxLength={80} className={fieldClass} />
        </Labeled>
        {method === "Template" ? (
          <Labeled label="Type">
            <select
              value={type}
              onChange={(e) => {
                setType(e.target.value);
                setClassification(null);
              }}
              className={fieldClass}
            >
              {types.map((t) => (
                <option key={t} value={t}>
                  {t.replace(/_/g, " ")}
                </option>
              ))}
            </select>
          </Labeled>
        ) : (
          <Labeled label="Category">
            <select value={category} onChange={(e) => setCategory(e.target.value as ObjectCategory)} className={fieldClass}>
              {OBJECT_CATEGORIES.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          </Labeled>
        )}
      </div>

      {method !== "Multi" && (
        <SizeFields
          label="Real size (cm)"
          value={size}
          onChange={(s) => {
            setSize(s);
            setClassification(null);
          }}
          hint={method === "SF3D" ? "optional" : undefined}
          names={method === "Template" && type === "bed" ? ["W", "H", "L"] : undefined}
        />
      )}

      {method === "Template" && type === "auto" && (
        <div className="space-y-1">
          <button
            type="button"
            onClick={checkType}
            disabled={!file || !sizeM || classifying}
            className="flex items-center gap-1.5 text-xs text-indigo-300 hover:text-indigo-200 disabled:text-zinc-600"
          >
            {classifying ? <Loader2 className="size-3.5 animate-spin" aria-hidden /> : <Wand2 className="size-3.5" aria-hidden />}
            Check automatic type
          </button>
          {classification && (
            <p className="text-[11px] text-zinc-400" title={classification.selection_explanation ?? undefined}>
              → <span className="text-zinc-200">{classification.selected_type.replace(/_/g, " ")}</span> ·{" "}
              {classification.selection_confidence.toFixed(2)}
            </p>
          )}
        </div>
      )}

      {method === "Multi" && (
        <>
          <SizeFields label="Table size (cm)" value={tableSize} onChange={setTableSize} hint="optional" />
          <SizeFields label="Chair size (cm)" value={chairSize} onChange={setChairSize} hint="optional" />
        </>
      )}

      <Advanced>
        <Num label="Points" value={points} step={1000} onChange={setPoints} placeholder={method === "Template" ? "default" : "50000"} />
        {method === "Template" && (
          <>
            <div className="grid grid-cols-3 gap-1.5">
              <Num label="Shelves" value={counts.shelves} onChange={(shelves) => setCounts((c) => ({ ...c, shelves }))} />
              <Num label="Drawers" value={counts.drawers} onChange={(drawers) => setCounts((c) => ({ ...c, drawers }))} />
              <Num label="Doors" value={counts.doors} onChange={(doors) => setCounts((c) => ({ ...c, doors }))} />
            </div>
            {type === "bed" && (
              <>
                <SizeFields label="Mattress (cm)" value={mattress} onChange={setMattress} hint="optional" names={["W", "T", "L"]} />
                <Num label="Drawer pulled out (cm)" value={drawerOpen} step={5} onChange={setDrawerOpen} />
              </>
            )}
          </>
        )}
        {method === "SF3D" && (
          <>
            <div className="grid grid-cols-2 gap-2">
              <Labeled label="Texture (px)">
                <select value={texture} onChange={(e) => setTexture(e.target.value)} className={fieldClass}>
                  {["512", "1024", "2048"].map((t) => (
                    <option key={t}>{t}</option>
                  ))}
                </select>
              </Labeled>
              <Labeled label="Remesh">
                <select value={remesh} onChange={(e) => setRemesh(e.target.value as (typeof REMESH)[number])} className={fieldClass}>
                  {REMESH.map((r) => (
                    <option key={r}>{r}</option>
                  ))}
                </select>
              </Labeled>
            </div>
            <div className="grid grid-cols-2 gap-2">
              <Num label="Foreground ratio" value={foreground} step={0.05} onChange={setForeground} />
              <Num label="Remesh vertices" value={targetVertices} step={1000} onChange={setTargetVertices} placeholder="auto" />
            </div>
            <label className="flex items-center gap-2 text-xs text-zinc-400">
              <input type="checkbox" checked={prepareRgba} onChange={(e) => setPrepareRgba(e.target.checked)} />
              Clean up transparent PNG
            </label>
          </>
        )}
        {method === "Multi" && (
          <>
            <Num label="Min. detection confidence" value={confidence} step={0.05} onChange={setConfidence} />
            <label className="flex items-center gap-2 text-xs text-zinc-400">
              <input type="checkbox" checked={reuse} onChange={(e) => setReuse(e.target.checked)} />
              Reuse one model per class
            </label>
          </>
        )}
      </Advanced>

      {error && <p className="text-xs text-rose-400">{error}</p>}

      <button
        type="submit"
        disabled={!canSubmit}
        className="flex w-full items-center justify-center gap-2 rounded-md bg-indigo-500 px-3 py-2 text-sm font-medium text-white transition-colors hover:bg-indigo-400 disabled:cursor-not-allowed disabled:bg-zinc-800 disabled:text-zinc-500"
      >
        {submitting && <Loader2 className="size-4 animate-spin" aria-hidden />}
        Generate
      </button>
    </form>
  );
}
