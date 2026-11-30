import { create } from "zustand";
import type { CatalogItem, ObjectCategory } from "@/lib/objectCatalog";

/**
 * Furniture generated from photos by the Module B service, reached through the
 * /api/module-b proxy. Mirrors the service's `Item` model (module_b/service/app.py).
 */

const API = "/api/module-b";

export type GenerationStatus = "queued" | "running" | "succeeded" | "failed";

export type GeneratedItem = {
  id: string;
  name: string;
  status: GenerationStatus;
  created_at: number;
  finished_at: number | null;
  error: string | null;
  requested_type: string;
  selected_type: string | null;
  selection_confidence: number | null;
  selection_explanation: string | null;
  /** Width, height, depth (bed: length) in meters, as requested. */
  dimensions_m: [number, number, number];
  parameters: Record<string, number>;
  image: string;
  ply: string | null;
  manifest: string | null;
  parts: { name: string; label: string | null; object_id: number; ply: string }[];
  aabb_min: [number, number, number] | null;
  aabb_max: [number, number, number] | null;
  warnings: string[];
};

export type GenerateRequest = {
  image: File;
  name?: string;
  type: string;
  /** Meters. */
  width: number;
  height: number;
  depth: number;
  shelfCount: number;
  drawerCount: number;
  doorCount: number;
};

/** "offline": the proxy answered but the service didn't (or isn't running). */
type ServiceStatus = "idle" | "loading" | "online" | "offline";

type State = {
  items: GeneratedItem[];
  service: ServiceStatus;
  types: string[];
  /** Loads the list (and keeps polling while jobs are pending). */
  refresh: () => Promise<void>;
  generate: (req: GenerateRequest) => Promise<GeneratedItem>;
  remove: (id: string) => Promise<void>;
};

const POLL_MS = 1000;
let pollTimer: ReturnType<typeof setTimeout> | null = null;

async function errorText(res: Response): Promise<string> {
  try {
    const body = await res.json();
    if (typeof body.detail === "string") return body.detail;
    if (Array.isArray(body.detail)) return body.detail.map((d: { msg?: string }) => d.msg).join("; ");
  } catch {
    // not JSON
  }
  return `${res.status} ${res.statusText}`;
}

const isPending = (it: GeneratedItem) => it.status === "queued" || it.status === "running";

export const useGeneratedFurniture = create<State>()((set, get) => ({
  items: [],
  service: "idle",
  types: [],

  refresh: async () => {
    if (pollTimer) {
      clearTimeout(pollTimer);
      pollTimer = null;
    }
    if (get().service === "idle") set({ service: "loading" });
    try {
      const [list, templates] = await Promise.all([
        fetch(`${API}/furniture`, { cache: "no-store" }),
        get().types.length ? null : fetch(`${API}/templates`, { cache: "no-store" }),
      ]);
      if (!list.ok) throw new Error(await errorText(list));
      const items = (await list.json()) as GeneratedItem[];
      const types = templates?.ok ? ((await templates.json()).types as string[]) : get().types;
      set({ items, types, service: "online" });
      if (items.some(isPending)) pollTimer = setTimeout(() => void get().refresh(), POLL_MS);
    } catch {
      set({ service: "offline" });
    }
  },

  generate: async (req) => {
    const form = new FormData();
    form.set("image", req.image);
    if (req.name?.trim()) form.set("name", req.name.trim());
    form.set("type", req.type);
    form.set("width_m", String(req.width));
    form.set("height_m", String(req.height));
    form.set("depth_m", String(req.depth));
    form.set("shelf_count", String(req.shelfCount));
    form.set("drawer_count", String(req.drawerCount));
    form.set("door_count", String(req.doorCount));
    const res = await fetch(`${API}/furniture`, { method: "POST", body: form });
    if (!res.ok) throw new Error(await errorText(res));
    const item = (await res.json()) as GeneratedItem;
    set((s) => ({ items: [item, ...s.items], service: "online" }));
    void get().refresh(); // starts polling
    return item;
  },

  remove: async (id) => {
    const res = await fetch(`${API}/furniture/${id}`, { method: "DELETE" });
    if (!res.ok && res.status !== 404) throw new Error(await errorText(res));
    set((s) => ({ items: s.items.filter((it) => it.id !== id) }));
  },
}));

// --- Catalog view ---------------------------------------------------------------

export const GENERATED_PREFIX = "mb-";

const CATEGORY_BY_TYPE: Record<string, ObjectCategory> = {
  bed: "Beds",
  table: "Tables",
  desk: "Tables",
  chair: "Seating",
};

export function generatedCategory(it: GeneratedItem): ObjectCategory {
  const type = it.selected_type ?? it.requested_type;
  return CATEGORY_BY_TYPE[type] ?? "Storage";
}

export function fileUrl(it: GeneratedItem, path: string): string {
  return `${API}/furniture/${it.id}/files/${path.split("/").map(encodeURIComponent).join("/")}`;
}

/**
 * A finished item as a catalog entry. Module B writes `module_b_metric_local`
 * PLYs (meters, Y-up, base at y = 0), the same frame as the bundled metric
 * objects, so they place the same way.
 */
export function toCatalogItem(it: GeneratedItem): CatalogItem | null {
  if (it.status !== "succeeded" || !it.ply) return null;
  // W × D × H in cm: from the measured bounds, else the requested size.
  const [w, h, d] =
    it.aabb_min && it.aabb_max
      ? it.aabb_max.map((v, i) => v - it.aabb_min![i])
      : it.dimensions_m;
  return {
    id: GENERATED_PREFIX + it.id,
    name: it.name,
    category: generatedCategory(it),
    url: fileUrl(it, it.ply),
    thumbnail: fileUrl(it, it.image),
    metric: true,
    dims: [Math.round(w * 100), Math.round(d * 100), Math.round(h * 100)],
  };
}

export function getGeneratedCatalogItem(catalogId: string): CatalogItem | undefined {
  if (!catalogId.startsWith(GENERATED_PREFIX)) return undefined;
  const id = catalogId.slice(GENERATED_PREFIX.length);
  const it = useGeneratedFurniture.getState().items.find((x) => x.id === id);
  return (it && toCatalogItem(it)) ?? undefined;
}
