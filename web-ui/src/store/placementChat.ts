import { create } from "zustand";
import { catalogItemForAsset, getCatalogItem } from "@/lib/objectCatalog";
import { getScene } from "@/lib/sceneCatalog";
import { useObjectStore, wrapDegrees, type Vec3 } from "@/store/objects";
import { useViewerStore } from "@/store/viewer";
import { focusObject } from "@/lib/focusObject";

/**
 * Chat that turns Chinese placement instructions into objects in the room via
 * the Module C service (module_c/service, reached through /api/module-c).
 *
 * Coordinates: Module C works in scan coordinates (meters, Z-up); the viewer
 * shows the scan rotated to Y-up and shifted by the scene offset:
 *   world = (x, z, -y) + offset      scan = (wx - ox, -(wz - oz), wy - oy)
 * A yaw about scan +Z equals the same yaw about world +Y.
 */

const API = "/api/module-c";
const POLL_MS = 700;

export type ChatMessage = {
  id: number;
  role: "user" | "assistant";
  text: string;
  status?: "pending" | "success" | "error";
  /** Objects this reply added, by placed-object id. */
  placed?: { objectId: string; name: string; detail: string }[];
};

type ServiceState = "unknown" | "online" | "offline";

type State = {
  messages: ChatMessage[];
  busy: boolean;
  service: ServiceState;
  model: string | null;
  checkService: () => Promise<void>;
  send: (instruction: string) => Promise<void>;
};

type Accepted = {
  asset: string;
  relation: string;
  reference: string;
  target_id: number;
  pose: { center: Vec3; rotation: Vec3 };
  base_center: Vec3;
  asset_size: Vec3;
  validation_pass: boolean;
};

type PlacementResult = {
  status: string;
  accepted: Accepted[];
  actions: {
    asset: string | null;
    reference: string | null;
    relation: string | null;
    grounding_status: string | null;
    candidates: { id: number; category: string }[];
  }[];
  wall_seconds: number | null;
};

type Job = { id: string; status: "queued" | "running" | "succeeded" | "failed"; error: string | null; result: PlacementResult | null };

let nextId = 1;
const msg = (m: Omit<ChatMessage, "id">): ChatMessage => ({ id: nextId++, ...m });

const RELATION_TEXT: Record<string, string> = { on: "on", next_to: "next to", under: "under", within: "inside" };

function toWorld([x, y, z]: Vec3, [ox, oy, oz]: Vec3): Vec3 {
  return [x + ox, z + oy, -y + oz];
}

/** The objects already in the room, as oriented boxes in scan coordinates. */
function existingBoxes(offset: Vec3) {
  const [ox, oy, oz] = offset;
  const boxes = [];
  for (const o of useObjectStore.getState().objects) {
    const item = getCatalogItem(o.catalogId);
    if (!o.visible || !item?.dims) continue;
    // Catalog dims are W × D × H (x, z, y); the object scale is x, y, z.
    const [w, d, h] = [item.dims[0] * o.scale[0], item.dims[1] * o.scale[2], item.dims[2] * o.scale[1]].map(
      (cm) => cm / 100,
    );
    const [wx, wy, wz] = o.position; // base center
    boxes.push({
      center: [wx - ox, -(wz - oz), wy - oy + h / 2],
      // Local x stays x; local z (depth) becomes scan -y.
      size: [w, d, h],
      yaw: o.rotationY,
      label: item.name,
    });
  }
  return boxes;
}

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

/** Plain-language reply for a non-success status. */
function explain(result: PlacementResult): string {
  const action = result.actions[0];
  const ref = action?.reference ?? "that reference";
  switch (result.status) {
    case "unsupported_or_invalid_instruction":
      return "I couldn't map that to an asset, a reference and a relation. Try e.g. 「把鯊魚擺到床上」. Assets: dog, shark, single chair; relations: next to, on, under.";
    case "reference_not_found":
      return `I couldn't find a ${ref} in this room's layout.`;
    case "reference_id_not_found":
      return `There's no ${ref} with that ID. Available: ${action?.candidates.map((c) => `#${c.id}`).join(", ") || "none"}.`;
    case "ambiguous_reference":
      return `There are several ${ref}s (${action?.candidates.map((c) => `#${c.id}`).join(", ")}). Say which one, e.g. by its ID or 「靠窗」/「靠門」.`;
    case "selector_landmark_not_found":
      return "This room's layout has no window or door to tell those apart. Use the object ID instead.";
    case "reference_interior_geometry_required":
      return "Placing inside containers isn't supported yet: the scan doesn't show their interior.";
    case "no_verified_pose":
      return `I couldn't find a spot ${RELATION_TEXT[action?.relation ?? ""] ?? "near"} the ${ref} that passes the collision, clearance and support checks. The object may be too big for that spot (e.g. the single chair is taller than the space under the desk), or other furniture is in the way.`;
    default:
      return `Placement ended with status "${result.status}".`;
  }
}

export const usePlacementChat = create<State>()((set, get) => ({
  messages: [
    msg({
      role: "assistant",
      text:
        "Tell me where to put things, in Chinese or English, e.g. 「把鯊魚擺到床上」 or 「把狗放到床旁邊」.\n" +
        "I can place the dog, shark and single chair next to, on or under furniture that Module C recognized in the room, and I check every pose against the scan before placing it.",
    }),
  ],
  busy: false,
  service: "unknown",
  model: null,

  checkService: async () => {
    try {
      const res = await fetch(`${API}/health`, { cache: "no-store" });
      const body = res.ok ? await res.json() : null;
      const llm = body?.llm;
      set({
        service: body?.ok ? "online" : "offline",
        model: llm ? `${llm.checkpoint ?? "MiniCPM5"} · ${llm.backend ?? "transformers"}` : null,
      });
    } catch {
      set({ service: "offline", model: null });
    }
  },

  send: async (instruction) => {
    const text = instruction.trim();
    if (!text || get().busy) return;
    const reply = msg({ role: "assistant", text: "Placing…", status: "pending" });
    set((s) => ({ messages: [...s.messages, msg({ role: "user", text }), reply], busy: true }));
    const finish = (patch: Partial<ChatMessage>) =>
      set((s) => ({ busy: false, messages: s.messages.map((m) => (m.id === reply.id ? { ...m, ...patch } : m)) }));

    const { sceneId, sceneOffset } = useViewerStore.getState();
    const scene = getScene(sceneId);
    if (!scene.placementRoom) {
      finish({
        status: "error",
        text: `AI placement needs a room that Module C has analyzed. Switch to ${getScene("module_c_demo").name} under Scene → Scans. (${scene.name} would need SpatialLM, which runs on a CUDA GPU.)`,
      });
      return;
    }
    if (!sceneOffset) {
      finish({ status: "error", text: "The room is still loading; try again in a moment." });
      return;
    }

    try {
      const res = await fetch(`${API}/rooms/${scene.placementRoom}/placements`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ instruction: text, existing: existingBoxes(sceneOffset) }),
      });
      if (!res.ok) throw new Error(await errorText(res));
      let job = (await res.json()) as Job;
      while (job.status === "queued" || job.status === "running") {
        await new Promise((r) => setTimeout(r, POLL_MS));
        const poll = await fetch(`${API}/placements/${job.id}`, { cache: "no-store" });
        if (!poll.ok) throw new Error(await errorText(poll));
        job = (await poll.json()) as Job;
      }
      if (job.status === "failed" || !job.result) throw new Error(job.error ?? "placement failed");
      const result = job.result;
      if (result.status !== "success") {
        finish({ status: "error", text: explain(result) });
        return;
      }

      // The room may have changed while the model was thinking.
      const offset = useViewerStore.getState().sceneOffset;
      if (useViewerStore.getState().sceneId !== sceneId || !offset) {
        finish({ status: "error", text: "The scene changed before the placement finished; nothing was added." });
        return;
      }
      const { add, update, select } = useObjectStore.getState();
      const placed: NonNullable<ChatMessage["placed"]> = [];
      for (const a of result.accepted) {
        const item = catalogItemForAsset(a.asset);
        if (!item) continue;
        const id = add(item.id, toWorld(a.base_center, offset));
        update(id, { rotationY: wrapDegrees(a.pose.rotation[2]) });
        placed.push({
          objectId: id,
          name: item.name,
          detail: `${RELATION_TEXT[a.relation] ?? a.relation} ${a.reference} #${a.target_id} · yaw ${Math.round(a.pose.rotation[2])}°`,
        });
      }
      if (placed.length) {
        const last = placed[placed.length - 1].objectId;
        select(last);
        focusObject(last);
      }
      const secs = result.wall_seconds ? ` in ${result.wall_seconds.toFixed(1)} s` : "";
      finish({
        status: "success",
        text: placed.length
          ? `Done${secs}. The pose passed the collision, clearance and support checks against the scan.`
          : "Module C placed an asset this viewer doesn't know.",
        placed,
      });
    } catch (e) {
      const detail = e instanceof Error ? e.message : String(e);
      finish({
        status: "error",
        text: `Module C couldn't run this: ${detail}\nIs the service running? cd module_c/service && ../.venv/bin/python -m uvicorn app:app --port 8110 (and llama-server for the model).`,
      });
      void get().checkService();
    }
  },
}));
