"use client";

import { useEffect, useMemo, useState, type FormEvent } from "react";
import Image from "next/image";
import { AlertTriangle, ImagePlus, Loader2, Search, Trash2, X } from "lucide-react";
import { OBJECT_CATALOG, OBJECT_CATEGORIES, type CatalogItem, type ObjectCategory } from "@/lib/objectCatalog";
import { getDropPoint } from "@/lib/objectInteraction";
import { useObjectStore } from "@/store/objects";
import {
  GENERATED_PREFIX,
  fileUrl,
  generatedCategory,
  toCatalogItem,
  useGeneratedFurniture,
  type GeneratedItem,
} from "@/store/generatedFurniture";
import { NumberField } from "@/components/ui/controls";

const CATEGORIES = ["All", ...OBJECT_CATEGORIES] as const;
type Category = "All" | ObjectCategory;

/** One card: a bundled item, or a generated one (possibly still running). */
type Card = {
  id: string;
  name: string;
  category: ObjectCategory;
  thumbnail: string;
  /** Placeable catalog entry; null while generating or after a failure. */
  item: CatalogItem | null;
  generated: GeneratedItem | null;
};

/** Catalog of object point clouds; metric ones can be added to the scene. */
export default function FurniturePanel() {
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState<Category>("All");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [showGenerate, setShowGenerate] = useState(false);
  const add = useObjectStore((s) => s.add);
  const generated = useGeneratedFurniture((s) => s.items);
  const refresh = useGeneratedFurniture((s) => s.refresh);
  const removeGenerated = useGeneratedFurniture((s) => s.remove);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const cards = useMemo<Card[]>(() => {
    const fromService = generated.map((g) => ({
      id: GENERATED_PREFIX + g.id,
      name: g.name,
      category: generatedCategory(g),
      thumbnail: fileUrl(g, g.image),
      item: toCatalogItem(g),
      generated: g,
    }));
    const bundled = OBJECT_CATALOG.map((it) => ({
      id: it.id,
      name: it.name,
      category: it.category,
      thumbnail: it.thumbnail,
      item: it.metric ? it : null,
      generated: null,
    }));
    return [...fromService, ...bundled];
  }, [generated]);

  const visible = useMemo(() => {
    const q = query.trim().toLowerCase();
    return cards.filter(
      (c) => (category === "All" || c.category === category) && (!q || c.name.toLowerCase().includes(q)),
    );
  }, [cards, query, category]);

  const selected = cards.find((c) => c.id === selectedId) ?? null;
  const addSelected = () => {
    if (selected?.item) add(selected.item.id, getDropPoint());
  };

  const deleteSelected = async () => {
    const g = selected?.generated;
    if (!g) return;
    setDeleteError(null);
    try {
      await removeGenerated(g.id);
      // Drop placed copies of it too; their point cloud is gone.
      const { objects, remove } = useObjectStore.getState();
      for (const o of objects) if (o.catalogId === GENERATED_PREFIX + g.id) remove(o.id);
      setSelectedId(null);
    } catch (e) {
      setDeleteError(e instanceof Error ? e.message : String(e));
    }
  };

  return (
    <div className="flex min-h-full flex-col">
      <div className="space-y-3 border-b border-zinc-800 px-4 py-4">
        <div className="flex gap-2">
          <label className="relative block flex-1">
            <span className="sr-only">Search furniture</span>
            <Search
              className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-zinc-500"
              aria-hidden
            />
            <input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Search furniture"
              className="w-full rounded-md border border-zinc-800 bg-zinc-900 py-1.5 pr-3 pl-8 text-sm text-zinc-100 placeholder:text-zinc-500 focus:border-indigo-500 focus:outline-none"
            />
          </label>
          <button
            type="button"
            onClick={() => setShowGenerate((v) => !v)}
            aria-expanded={showGenerate}
            title="Generate furniture from a photo"
            className={`flex shrink-0 items-center gap-1.5 rounded-md px-2.5 text-xs font-medium transition-colors ${
              showGenerate ? "bg-indigo-500 text-white" : "bg-zinc-800 text-zinc-300 hover:bg-zinc-700"
            }`}
          >
            <ImagePlus className="size-4" aria-hidden />
            From photo
          </button>
        </div>
        <div className="flex flex-wrap gap-1.5" role="tablist" aria-label="Categories">
          {CATEGORIES.map((c) => (
            <button
              key={c}
              type="button"
              role="tab"
              aria-selected={category === c}
              onClick={() => setCategory(c)}
              className={`rounded-full px-2.5 py-1 text-xs transition-colors ${
                category === c
                  ? "bg-indigo-500 text-white"
                  : "bg-zinc-800 text-zinc-400 hover:bg-zinc-700 hover:text-zinc-200"
              }`}
            >
              {c}
            </button>
          ))}
        </div>
      </div>

      {showGenerate && (
        <GenerateForm
          onClose={() => setShowGenerate(false)}
          onQueued={(id) => {
            setSelectedId(GENERATED_PREFIX + id);
            setCategory("All");
            setQuery("");
          }}
        />
      )}

      <div className="flex-1 px-4 py-4">
        {visible.length === 0 ? (
          <p className="py-8 text-center text-sm text-zinc-500">No furniture matches.</p>
        ) : (
          <ul className="grid grid-cols-2 gap-2">
            {visible.map((c) => (
              <li key={c.id}>
                <FurnitureCard
                  card={c}
                  active={c.id === selectedId}
                  onSelect={() => setSelectedId(c.id === selectedId ? null : c.id)}
                  onAdd={() => c.item && add(c.item.id, getDropPoint())}
                />
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="sticky bottom-0 border-t border-zinc-800 bg-zinc-950 px-4 py-3">
        <p className="mb-2 truncate text-xs text-zinc-500">
          {selected ? (
            <>
              Selected: <span className="text-zinc-200">{selected.name}</span>
            </>
          ) : (
            "Select an item to place"
          )}
        </p>
        {deleteError && <p className="mb-2 text-xs text-rose-400">{deleteError}</p>}
        <div className="flex gap-2">
          <button
            type="button"
            disabled={!selected?.item}
            onClick={addSelected}
            className="flex-1 rounded-md bg-indigo-500 px-3 py-2 text-sm font-medium text-white transition-colors hover:bg-indigo-400 disabled:cursor-not-allowed disabled:bg-zinc-800 disabled:text-zinc-500"
          >
            Add to scene
          </button>
          {selected?.generated && (
            <button
              type="button"
              onClick={deleteSelected}
              disabled={selected.generated.status === "running"}
              title="Delete this generated item"
              className="rounded-md bg-zinc-800 px-3 text-zinc-300 transition-colors hover:bg-rose-500/20 hover:text-rose-300 disabled:cursor-not-allowed disabled:opacity-50"
            >
              <Trash2 className="size-4" aria-hidden />
              <span className="sr-only">Delete</span>
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

function FurnitureCard({
  card,
  active,
  onSelect,
  onAdd,
}: {
  card: Card;
  active: boolean;
  onSelect: () => void;
  onAdd: () => void;
}) {
  const g = card.generated;
  const pending = g?.status === "queued" || g?.status === "running";
  const failed = g?.status === "failed";
  // Bundled items without a metric size can't be used; generated ones stay
  // selectable so they can be deleted.
  const disabled = !card.item && !g;
  const dims = card.item?.dims;

  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onSelect}
      onDoubleClick={() => card.item && onAdd()}
      aria-pressed={active}
      title={
        failed
          ? `Generation failed: ${g.error ?? "unknown error"}`
          : pending
            ? "Generating…"
            : card.item
              ? "Double-click to add"
              : "No metric size yet (normalized units)"
      }
      className={`w-full rounded-lg border p-2 text-left transition-colors disabled:cursor-not-allowed ${
        active
          ? "border-indigo-500 bg-indigo-500/10"
          : "border-zinc-800 enabled:hover:border-zinc-700 enabled:hover:bg-zinc-900"
      }`}
    >
      <span className="relative mb-2 block aspect-[4/3] overflow-hidden rounded-md bg-zinc-900">
        <Image
          src={card.thumbnail}
          alt=""
          fill
          sizes="128px"
          unoptimized
          className={`object-cover ${card.item ? "" : "opacity-40 grayscale"}`}
        />
        {pending && (
          <span className="absolute inset-0 flex items-center justify-center gap-1.5 bg-black/50 text-xs text-zinc-100">
            <Loader2 className="size-4 animate-spin" aria-hidden />
            {g.status === "queued" ? "Queued" : "Generating"}
          </span>
        )}
        {failed && (
          <span className="absolute right-1 bottom-1 flex items-center gap-1 rounded bg-black/70 px-1.5 py-0.5 text-[10px] text-rose-300">
            <AlertTriangle className="size-3" aria-hidden />
            Failed
          </span>
        )}
        {g && !pending && !failed && (
          <span className="absolute top-1 left-1 rounded bg-indigo-500/90 px-1.5 py-0.5 text-[10px] text-white">
            Generated
          </span>
        )}
        {!g && !card.item && (
          <span className="absolute right-1 bottom-1 rounded bg-black/70 px-1.5 py-0.5 text-[10px] text-amber-300">
            Needs scale
          </span>
        )}
      </span>
      <span className={`block truncate text-sm ${card.item ? "text-zinc-100" : "text-zinc-500"}`}>{card.name}</span>
      <span className="block truncate font-mono text-[11px] text-zinc-500">
        {dims ? `${dims.join(" × ")} cm` : failed ? "failed" : pending ? "…" : "size unknown"}
      </span>
    </button>
  );
}

const FALLBACK_TYPES = ["auto", "bed", "wardrobe", "shelf", "table", "desk", "chair", "bookshelf",
  "open_shelf", "drawer_cabinet", "cabinet", "tv_stand", "nightstand"];

const fieldClass =
  "h-8 w-full rounded-md border border-zinc-800 bg-zinc-900 px-2 text-xs text-zinc-100 focus:border-indigo-500 focus:outline-none";

/** Photo + size form that queues a Module B job. */
function GenerateForm({ onClose, onQueued }: { onClose: () => void; onQueued: (id: string) => void }) {
  const service = useGeneratedFurniture((s) => s.service);
  const serviceTypes = useGeneratedFurniture((s) => s.types);
  const generate = useGeneratedFurniture((s) => s.generate);
  const types = serviceTypes.length ? serviceTypes : FALLBACK_TYPES;

  // The chosen photo and its object URL for the preview.
  const [photo, setPhoto] = useState<{ file: File; url: string } | null>(null);
  const file = photo?.file ?? null;
  const [name, setName] = useState("");
  const [type, setType] = useState("auto");
  // Centimeters in the form, meters for the service.
  const [size, setSize] = useState({ w: "", h: "", d: "" });
  const [counts, setCounts] = useState({ shelves: "4", drawers: "3", doors: "2" });
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Release the previous preview URL when the photo changes or the form closes.
  useEffect(() => () => {
    if (photo) URL.revokeObjectURL(photo.url);
  }, [photo]);
  const choosePhoto = (f: File | null) => setPhoto(f ? { file: f, url: URL.createObjectURL(f) } : null);

  const cm = [size.w, size.h, size.d].map(Number);
  const sizeValid = [size.w, size.h, size.d].every((v) => v.trim() !== "") && cm.every((v) => v > 0 && v <= 1000);
  const canSubmit = !!file && sizeValid && !submitting && service !== "offline";

  const onSubmit = async (e: FormEvent) => {
    e.preventDefault();
    if (!canSubmit || !file) return;
    setSubmitting(true);
    setError(null);
    try {
      const item = await generate({
        image: file,
        name,
        type,
        width: cm[0] / 100,
        height: cm[1] / 100,
        depth: cm[2] / 100,
        shelfCount: Number(counts.shelves) || 0,
        drawerCount: Number(counts.drawers) || 0,
        doorCount: Number(counts.doors) || 0,
      });
      onQueued(item.id);
      choosePhoto(null);
      setName("");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <form onSubmit={onSubmit} className="space-y-3 border-b border-zinc-800 bg-zinc-900/40 px-4 py-4">
      <div className="flex items-center justify-between">
        <h3 className="text-[11px] font-semibold tracking-wider text-zinc-500 uppercase">Generate from photo</h3>
        <button
          type="button"
          onClick={onClose}
          className="rounded p-0.5 text-zinc-500 hover:text-zinc-200"
          aria-label="Close generator"
        >
          <X className="size-4" aria-hidden />
        </button>
      </div>

      {service === "offline" && (
        <p className="rounded-md border border-amber-500/30 bg-amber-500/10 px-2.5 py-2 text-xs leading-5 text-amber-200">
          Module B service is offline. Start it with
          <code className="mt-1 block font-mono text-[11px] text-amber-100">
            cd module_b/service && uv run uvicorn app:app --port 8100
          </code>
        </p>
      )}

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
          PNG, JPEG or WebP, up to 15 MB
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
        <label className="text-xs text-zinc-400">
          Name
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="optional"
            maxLength={80}
            className={`mt-1 ${fieldClass}`}
          />
        </label>
        <label className="text-xs text-zinc-400">
          Type
          <select value={type} onChange={(e) => setType(e.target.value)} className={`mt-1 ${fieldClass}`}>
            {types.map((t) => (
              <option key={t} value={t}>
                {t.replace(/_/g, " ")}
              </option>
            ))}
          </select>
        </label>
      </div>

      <div>
        <div className="mb-1 text-xs text-zinc-400">
          Real size (cm){type === "bed" && <span className="text-zinc-500"> · D = length</span>}
        </div>
        <div className="grid grid-cols-3 gap-1.5">
          <NumberField label="W" value={size.w} unit="cm" step={1} onChange={(w) => setSize((s) => ({ ...s, w }))} />
          <NumberField label="H" value={size.h} unit="cm" step={1} onChange={(h) => setSize((s) => ({ ...s, h }))} />
          <NumberField label="D" value={size.d} unit="cm" step={1} onChange={(d) => setSize((s) => ({ ...s, d }))} />
        </div>
      </div>

      <details className="text-xs text-zinc-400">
        <summary className="cursor-pointer hover:text-zinc-200">Parts (shelves, drawers, doors)</summary>
        <div className="mt-2 grid grid-cols-3 gap-1.5">
          <NumberField label="S" value={counts.shelves} step={1} onChange={(shelves) => setCounts((c) => ({ ...c, shelves }))} />
          <NumberField label="Dr" value={counts.drawers} step={1} onChange={(drawers) => setCounts((c) => ({ ...c, drawers }))} />
          <NumberField label="Do" value={counts.doors} step={1} onChange={(doors) => setCounts((c) => ({ ...c, doors }))} />
        </div>
        <p className="mt-1.5 text-[11px] leading-4 text-zinc-500">Used only by templates that have these parts.</p>
      </details>

      {error && <p className="text-xs text-rose-400">{error}</p>}

      <button
        type="submit"
        disabled={!canSubmit}
        className="flex w-full items-center justify-center gap-2 rounded-md bg-indigo-500 px-3 py-2 text-sm font-medium text-white transition-colors hover:bg-indigo-400 disabled:cursor-not-allowed disabled:bg-zinc-800 disabled:text-zinc-500"
      >
        {submitting && <Loader2 className="size-4 animate-spin" aria-hidden />}
        Generate
      </button>
      <p className="text-[11px] leading-4 text-zinc-500">
        Hard-surface templates (beds, wardrobes, shelves, tables…). Soft or curved items need SF3D (GPU), not
        available here yet.
      </p>
    </form>
  );
}
