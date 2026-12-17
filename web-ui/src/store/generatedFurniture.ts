import { create } from "zustand";
import type { CatalogItem, ObjectCategory } from "@/lib/objectCatalog";

/**
 * Furniture generated from photos by the Module B service, reached through the
 * /api/module-b proxy. Mirrors the service's models (module_b/service/app.py).
 */

const API = "/api/module-b";

export type GenerationStatus = "queued" | "running" | "succeeded" | "failed";
export type GenerationMethod = "parametric" | "sf3d" | "multi";
type V3 = [number, number, number];

export type GeneratedPart = {
  name: string;
  label: string | null;
  object_id: number;
  ply: string;
  glb: string | null;
  metric: boolean;
  size: V3 | null;
  offset: V3;
  confidence: number | null;
};

export type GeneratedItem = {
  id: string;
  name: string;
  status: GenerationStatus;
  /** parametric: hard-surface templates; sf3d: one object; multi: YOLO11 + SF3D per instance. */
  method: GenerationMethod;
  /** Torch device SF3D / YOLO ran on. */
  device: string | null;
  /** Category chosen by the user (SF3D, multi); templates derive it from the type. */
  category: ObjectCategory | null;
  /** Whether the PLY is in meters; SF3D without a size stays normalized. */
  metric: boolean;
  created_at: number;
  finished_at: number | null;
  error: string | null;
  requested_type: string;
  selected_type: string | null;
  selection_method: string | null;
  selection_confidence: number | null;
  selection_explanation: string | null;
  /** Width, height, depth (bed: length) in meters, as requested. */
  dimensions_m: V3 | null;
  parameters: Record<string, unknown>;
  image: string;
  input_used: string | null;
  ply: string | null;
  glb: string | null;
  manifest: string | null;
  preview: string | null;
  segmentation_preview: string | null;
  parts: GeneratedPart[];
  point_count: number | null;
  aabb_min: V3 | null;
  aabb_max: V3 | null;
  warnings: string[];
  version: number;
};

type Common = { image: File; name?: string; points?: number };

export type GenerateRequest =
  | (Common & {
      method: "parametric";
      type: string;
      /** Meters. */
      size: V3;
      shelfCount: number;
      drawerCount: number;
      doorCount: number;
      /** Bed only: width, thickness, length in meters (inferred when omitted). */
      mattress?: V3 | null;
      drawerOpen?: number;
    })
  | (Common & {
      method: "sf3d";
      category: ObjectCategory;
      /** Meters; without it the result is normalized and must be calibrated to place it. */
      size: V3 | null;
      textureResolution?: number;
      foregroundRatio?: number;
      remesh?: "none" | "triangle" | "quad";
      targetVertexCount?: number;
      prepareRgba?: boolean;
    })
  | (Common & {
      method: "multi";
      category: ObjectCategory;
      /** Real sizes per detected class, meters (instances without one stay normalized). */
      tableSize?: V3 | null;
      chairSize?: V3 | null;
      confidence?: number;
      reusePrototypes?: boolean;
    });

/** Whether the service can run a route, and on which torch device. */
export type RouteStatus = { available: boolean; device: string; reason: string | null };

export type Classification = {
  selected_type: string;
  selection_method: string;
  selection_confidence: number;
  selection_explanation: string | null;
};

export type ExportResult = { id: string; ply: string; manifest: string; point_count: number; objects: number };

/** "offline": the proxy answered but the service didn't (or isn't running). */
type ServiceStatus = "idle" | "loading" | "online" | "offline";

type State = {
  items: GeneratedItem[];
  service: ServiceStatus;
  types: string[];
  sf3d: RouteStatus | null;
  multi: RouteStatus | null;
  /** Loads the list (and keeps polling while jobs are pending). */
  refresh: () => Promise<void>;
  generate: (req: GenerateRequest) => Promise<GeneratedItem>;
  classify: (image: File, size: V3, type: string) => Promise<Classification>;
  calibrate: (id: string, size: V3, objectId?: number) => Promise<GeneratedItem>;
  remove: (id: string) => Promise<void>;
};

const POLL_MS = 1000;
let pollTimer: ReturnType<typeof setTimeout> | null = null;

export async function errorText(res: Response): Promise<string> {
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

function setSize(form: FormData, prefix: string, size: V3 | null | undefined, names = ["width", "height", "depth"]) {
  if (!size) return;
  names.forEach((n, i) => form.set(`${prefix}${n}_m`, String(size[i])));
}

export const useGeneratedFurniture = create<State>()((set, get) => ({
  items: [],
  service: "idle",
  types: [],
  sf3d: null,
  multi: null,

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
      const info = templates?.ok ? await templates.json() : null;
      set({
        items,
        types: info?.types ?? get().types,
        sf3d: info?.sf3d ?? get().sf3d,
        multi: info?.multi ?? get().multi,
        service: "online",
      });
      if (items.some(isPending)) pollTimer = setTimeout(() => void get().refresh(), POLL_MS);
    } catch {
      set({ service: "offline" });
    }
  },

  generate: async (req) => {
    const form = new FormData();
    form.set("image", req.image);
    form.set("method", req.method);
    if (req.name?.trim()) form.set("name", req.name.trim());
    if (req.points) form.set("points", String(req.points));
    if (req.method === "parametric") {
      setSize(form, "", req.size);
      form.set("type", req.type);
      form.set("shelf_count", String(req.shelfCount));
      form.set("drawer_count", String(req.drawerCount));
      form.set("door_count", String(req.doorCount));
      setSize(form, "mattress_", req.mattress, ["width", "thickness", "length"]);
      if (req.drawerOpen !== undefined) form.set("drawer_open_m", String(req.drawerOpen));
    } else if (req.method === "sf3d") {
      setSize(form, "", req.size);
      form.set("category", req.category);
      if (req.textureResolution) form.set("texture_resolution", String(req.textureResolution));
      if (req.foregroundRatio) form.set("foreground_ratio", String(req.foregroundRatio));
      if (req.remesh) form.set("remesh", req.remesh);
      if (req.targetVertexCount !== undefined) form.set("target_vertex_count", String(req.targetVertexCount));
      form.set("prepare_rgba", String(!!req.prepareRgba));
    } else {
      form.set("category", req.category);
      setSize(form, "table_", req.tableSize);
      setSize(form, "chair_", req.chairSize);
      if (req.confidence) form.set("confidence", String(req.confidence));
      form.set("reuse_class_prototypes", String(!!req.reusePrototypes));
    }
    const res = await fetch(`${API}/furniture`, { method: "POST", body: form });
    if (!res.ok) throw new Error(await errorText(res));
    const item = (await res.json()) as GeneratedItem;
    set((s) => ({ items: [item, ...s.items], service: "online" }));
    void get().refresh(); // starts polling
    return item;
  },

  classify: async (image, size, type) => {
    const form = new FormData();
    form.set("image", image);
    setSize(form, "", size);
    form.set("type", type);
    const res = await fetch(`${API}/classify`, { method: "POST", body: form });
    if (!res.ok) throw new Error(await errorText(res));
    return (await res.json()) as Classification;
  },

  calibrate: async (id, size, objectId) => {
    const res = await fetch(`${API}/furniture/${id}/calibrate`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ size, object_id: objectId ?? null }),
    });
    if (!res.ok) throw new Error(await errorText(res));
    const item = (await res.json()) as GeneratedItem;
    set((s) => ({ items: s.items.map((it) => (it.id === id ? item : it)) }));
    return item;
  },

  remove: async (id) => {
    const res = await fetch(`${API}/furniture/${id}`, { method: "DELETE" });
    if (!res.ok && res.status !== 404) throw new Error(await errorText(res));
    const version = get().items.find((it) => it.id === id)?.version ?? 0;
    set((s) => ({ items: s.items.filter((it) => it.id !== id) }));
    // Module C's copies, when AI placement used it.
    for (let v = 0; v <= version; v++) {
      void fetch(`/api/module-c/assets/mb_${id}_${v}`, { method: "DELETE" }).catch(() => undefined);
    }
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
  if (it.category) return it.category;
  const type = it.selected_type ?? it.requested_type;
  return CATEGORY_BY_TYPE[type] ?? "Storage";
}

export function fileUrl(it: GeneratedItem, path: string): string {
  return `${API}/furniture/${it.id}/files/${path.split("/").map(encodeURIComponent).join("/")}`;
}

export function exportFileUrl(exportId: string, path: string): string {
  return `${API}/exports/${exportId}/files/${path.split("/").map(encodeURIComponent).join("/")}`;
}

/**
 * A finished, metric item as a catalog entry. Module B writes
 * `module_b_metric_local` PLYs (meters, Y-up, base at y = 0), the same frame
 * as the bundled metric objects, so they place the same way.
 */
export function toCatalogItem(it: GeneratedItem): CatalogItem | null {
  if (it.status !== "succeeded" || !it.ply || it.metric === false) return null;
  // W × D × H in cm: from the measured bounds, else the requested size.
  const [w, h, d] =
    it.aabb_min && it.aabb_max ? it.aabb_max.map((v, i) => v - it.aabb_min![i]) : (it.dimensions_m ?? [0, 0, 0]);
  return {
    id: GENERATED_PREFIX + it.id,
    name: it.name,
    category: generatedCategory(it),
    url: fileUrl(it, it.ply),
    thumbnail: fileUrl(it, it.image),
    metric: true,
    dims: [Math.round(w * 100), Math.round(d * 100), Math.round(h * 100)],
    partNames: Object.fromEntries(it.parts.map((p) => [p.object_id, p.label ? `${p.name}` : p.name])),
    source: { kind: "generated", id: it.id },
    // Sent to Module C when an instruction names it; a calibration changes the version.
    placementAsset: `mb_${it.id}_${it.version}`,
    aiName: it.name,
  };
}

export function getGeneratedCatalogItem(catalogId: string): CatalogItem | undefined {
  if (!catalogId.startsWith(GENERATED_PREFIX)) return undefined;
  const id = catalogId.slice(GENERATED_PREFIX.length);
  const it = useGeneratedFurniture.getState().items.find((x) => x.id === id);
  return (it && toCatalogItem(it)) ?? undefined;
}
