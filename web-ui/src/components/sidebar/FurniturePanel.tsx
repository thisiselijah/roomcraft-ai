"use client";

import { useEffect, useMemo, useState } from "react";
import Image from "next/image";
import { AlertTriangle, ImagePlus, Loader2, Search, Trash2 } from "lucide-react";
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
import GenerateForm from "./GenerateForm";
import GeneratedDetails from "./GeneratedDetails";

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

      {selected?.generated && <GeneratedDetails item={selected.generated} />}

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
            {g.method === "multi" ? `Set · ${g.parts.length}` : "Generated"}
          </span>
        )}
        {g && !pending && !failed && !card.item && (
          <span className="absolute right-1 bottom-1 rounded bg-black/70 px-1.5 py-0.5 text-[10px] text-amber-300">
            Needs size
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
