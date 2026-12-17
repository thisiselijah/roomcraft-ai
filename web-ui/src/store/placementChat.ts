import { create } from "zustand";
import { liftObject, turnObject } from "@/lib/adjustObject";
import {
  adjustText,
  advance,
  categoryName,
  checkedPlace,
  CLAIMS,
  decide,
  EXAMPLES,
  fromReading,
  offers,
  RELATION_NAMES,
  say,
  targetName,
  type Adjust,
  type Choice,
  type Context,
  type Outcome,
  type Pending,
  type Place,
  targetNames,
  type Reading,
  type Relation,
  type RoomInfo,
  type Task,
} from "@/lib/dialog";
import { catalogItemForAsset, generatedItems, getCatalogItem, OBJECT_CATALOG, type CatalogItem } from "@/lib/objectCatalog";
import { DEFAULT_SCENE_ID, getScene, type SceneInfo } from "@/lib/sceneCatalog";
import { getHeading } from "@/lib/objectInteraction";
import { useObjectStore, wrapDegrees, type PlacedObject, type Vec3 } from "@/store/objects";
import { useViewerStore } from "@/store/viewer";
import { focusObject } from "@/lib/focusObject";
import { reduceForPlacement } from "@/lib/ply";
import { useGeneratedFurniture } from "@/store/generatedFurniture";
import { closeMobileSheet } from "@/store/mobileSheet";
import { useLocalRooms } from "@/store/localRooms";

/**
 * Chat that places, moves and removes furniture. lib/dialog.ts works out what is
 * meant and asks for what is missing; the Module C service (module_c/service,
 * reached through /api/module-c) finds a spot, and its language model reads the
 * places the dialog has no words for.
 *
 * Coordinates: Module C works in scan coordinates (meters, Z-up); the viewer
 * shows the scan rotated to Y-up and shifted by the scene offset:
 *   world = (x, z, -y) + offset      scan = (wx - ox, -(wz - oz), wy - oy)
 * A yaw about scan +Z equals the same yaw about world +Y.
 *
 * The user's own rooms stay on this computer; Module C only borrows them. For
 * the first placement in one it is sent what SpatialLM reads (positions and
 * colors on its 2.5 cm grid, lib/ply.ts) and returns the layout, kept here with
 * the room. Module C drops the colors then, and the rest once unused for a
 * while; after that it is sent positions and the layout. A placement itself is
 * the instruction and the boxes above, deleted there once the result is here.
 */

const API = "/api/module-c";
const POLL_MS = 250;

export type ChatMessage = {
  id: number;
  role: "user" | "assistant";
  text: string;
  status?: "pending" | "success" | "error";
  /** Answers to tap, while this is the last message. */
  choices?: Choice[];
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
  /** A typed message, or a tapped choice. */
  send: (input: string | Choice) => Promise<void>;
};

type Accepted = {
  asset: string;
  relation: string;
  reference: string;
  target_id: number | string;
  pose: { center: Vec3; rotation: Vec3 };
  base_center: Vec3;
  asset_size: Vec3;
  validation_pass: boolean;
  /** Stands in the way of a door; nowhere else was free. */
  blocks_door?: boolean | null;
  /** Whether its back is against a wall; null when it needn't be. */
  back_to_wall?: boolean | null;
};

type PlacementResult = {
  status: string;
  accepted: Accepted[];
  actions: {
    asset: string | null;
    reference: string | null;
    relation: string | null;
    grounding_status: string | null;
    candidates: { id: number | string; category: string }[];
  }[];
  /** Where it does fit, when there was no free spot; null when not looked for. */
  alternatives: { id: number | string; category: string; relation: Relation }[] | null;
  wall_seconds: number | null;
};

type Job = { id: string; status: "queued" | "running" | "succeeded" | "failed"; error: string | null; result: PlacementResult | null };

type PlacementRoom = {
  status: Job["status"];
  error: string | null;
  /** What it is doing, e.g. waiting for the GPU. */
  stage: string | null;
  layout?: string;
} & Partial<RoomInfo>;

let nextId = 1;
const msg = (m: Omit<ChatMessage, "id">): ChatMessage => ({ id: nextId++, ...m });

function toWorld([x, y, z]: Vec3, [ox, oy, oz]: Vec3): Vec3 {
  return [x + ox, z + oy, -y + oz];
}

/** The objects already in the room, as oriented boxes in scan coordinates. */
function existingBoxes(offset: Vec3, except?: string) {
  const [ox, oy, oz] = offset;
  const boxes = [];
  const ids: string[] = [];
  for (const o of useObjectStore.getState().objects) {
    const item = getCatalogItem(o.catalogId);
    if (!o.visible || !item?.dims || o.id === except) continue;
    ids.push(o.id);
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
  return { boxes, ids };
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

/**
 * Makes sure Module C has a room. It only borrows a local one: if it doesn't
 * have it (first use, expired, restarted), send it again, with the layout when
 * already known so that it isn't recognized twice.
 */
async function ensurePlacementRoom(scene: SceneInfo, room: string, onProgress: (text: string) => void): Promise<RoomInfo> {
  const { rooms, setLayout } = useLocalRooms.getState();
  const get = () => fetch(`${API}/rooms/${room}`, { cache: "no-store" });
  let res = await get();
  let state = res.ok ? ((await res.json()) as PlacementRoom) : null;
  if (scene.local && (res.status === 404 || state?.status === "failed")) {
    const layout = rooms.find((r) => r.id === scene.id)?.layout;
    onProgress(layout ? "正在準備房間…" : "第一次使用這個房間，正在辨識裡面的家具…");
    const ply = await fetch(scene.url).then((r) => r.blob());
    const form = new FormData();
    form.set("room_id", room);
    form.set("cloud", await reduceForPlacement(ply, !layout), "room.ply");
    if (layout) form.set("layout", new Blob([layout], { type: "text/plain" }), "layout.txt");
    res = await fetch(`${API}/rooms`, { method: "POST", body: form });
    state = res.ok ? ((await res.json()) as PlacementRoom) : null;
  }
  if (!scene.local && room !== "demo" && (res.status === 404 || state?.status === "failed")) {
    // One of the server's own scans: Module C reads it from the scene folder.
    onProgress("正在準備房間…");
    const form = new FormData();
    form.set("scene", room);
    res = await fetch(`${API}/rooms`, { method: "POST", body: form });
    if (res.status === 409) res = await get(); // someone else just did
    state = res.ok ? ((await res.json()) as PlacementRoom) : null;
  }
  if (!state) throw new Error(await errorText(res));
  while (state.status === "queued" || state.status === "running") {
    if (state.stage) onProgress(/GPU/.test(state.stage) ? "正在等待 GPU…" : "正在辨識房間裡的家具…");
    await new Promise((r) => setTimeout(r, POLL_MS));
    res = await get();
    if (!res.ok) throw new Error(await errorText(res));
    state = (await res.json()) as PlacementRoom;
  }
  if (state.status === "failed") {
    throw new Error(`無法辨識這個房間（${state.error ?? "原因不明"}）`);
  }
  // Only saves the next recognition, so a full disk must not stop this placement.
  if (scene.local && state.layout) await setLayout(scene.id, state.layout).catch(() => undefined);
  return {
    objects: state.objects ?? [],
    openings: state.openings ?? { windows: [], doors: [] },
    walls: state.walls ?? 0,
  };
}

/** Gives Module C one of the user's own pieces of furniture, unless it has it already. */
async function ensureGeneratedAsset(it: CatalogItem, onProgress: (text: string) => void): Promise<void> {
  const res = await fetch(`${API}/assets`, { cache: "no-store" });
  if (!res.ok) throw new Error(await errorText(res));
  if (((await res.json()) as { name: string }[]).some((a) => a.name === it.placementAsset)) return;
  onProgress(`正在準備${it.name}…`);
  const ply = await fetch(it.url);
  if (!ply.ok) throw new Error(await errorText(ply));
  const form = new FormData();
  form.set("name", it.placementAsset!);
  form.set("up_axis", "y");
  form.set("aliases", it.name.trim());
  form.set("file", await ply.blob(), "furniture.ply");
  const added = await fetch(`${API}/assets`, { method: "POST", body: form });
  if (!added.ok) throw new Error(await errorText(added));
}

const nameOf = (it: CatalogItem | undefined) => it?.aiName ?? it?.name ?? "這件家具";

/** Where the chat put an object, for as long as it stays there: 床旁邊的狗. */
const spots = new Map<string, { text: string; place: Place; position: Vec3 }>();

/** The furniture and placed objects the dialog can talk about. */
function dialogContext(room: RoomInfo | null): Context {
  const { objects, selectedId } = useObjectStore.getState();
  return {
    items: [...OBJECT_CATALOG, ...generatedItems()]
      .filter((it) => it.placementAsset)
      .map((it) => ({
        id: it.id,
        asset: it.source.kind === "bundled" ? it.placementAsset! : null,
        name: nameOf(it),
        size: it.dims?.join(" × "),
        small: !!it.dims && Math.max(...it.dims) <= 80,
      })),
    placed: objects.map((o) => {
      const known = spots.get(o.id);
      const spot = known?.position.every((v, i) => v === o.position[i]) ? known : undefined;
      return {
        objectId: o.id,
        itemId: o.catalogId,
        name: nameOf(getCatalogItem(o.catalogId)),
        where: spot?.text,
        place: spot?.place,
      };
    }),
    current: selectedId ?? objects.at(-1)?.id ?? null,
    room,
  };
}

/** Takes back the last change by chat, and only that one. */
let lastChange: { undo: () => void; text: string; sceneId: string } | null = null;
const UNDO: Choice = { label: "復原", fill: { undo: true } };

async function runPlacement(room: string, body: object): Promise<PlacementResult> {
  const res = await fetch(`${API}/rooms/${room}/placements`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error(await errorText(res));
  let job = (await res.json()) as Job;
  while (job.status === "queued" || job.status === "running") {
    await new Promise((r) => setTimeout(r, POLL_MS));
    const poll = await fetch(`${API}/placements/${job.id}`, { cache: "no-store" });
    if (!poll.ok) throw new Error(await errorText(poll));
    job = (await poll.json()) as Job;
  }
  // The result is here; Module C needn't keep the instruction.
  void fetch(`${API}/placements/${job.id}`, { method: "DELETE" }).catch(() => undefined);
  if (job.status === "failed" || !job.result) throw new Error(job.error ?? "placement failed");
  return job.result;
}

/** How long the model may think before the rules answer instead. */
const READ_MS = 12000;

/** Has the model read a message the rules aren't sure about: something to do, or a reply. */
async function readMessage(
  out: Extract<Outcome, { type: "chat" }>,
  messages: ChatMessage[],
  room: RoomInfo | null,
): Promise<Outcome> {
  const context = dialogContext(room);
  const count = new Map<string, number>();
  for (const o of room?.objects ?? []) count.set(categoryName(o.category), (count.get(categoryName(o.category)) ?? 0) + 1);
  try {
    const res = await fetch(`${API}/chat`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      signal: AbortSignal.timeout(READ_MS),
      body: JSON.stringify({
        messages: messages.filter((m) => m.status !== "pending").slice(-9).map((m) => ({ role: m.role, text: m.text.slice(0, 500) })),
        items: context.items.slice(0, 40).map((it) => `${it.name} ${getCatalogItem(it.id)?.dims?.join("×") ?? ""}`.slice(0, 200)),
        room: [...count].slice(0, 40).map(([name, n]) => (n > 1 ? `${name} ${n} 個` : name)),
        placed: context.placed.slice(0, 60).map((p) =>
          `${p.name}${p.where ? `（在${p.where}${p.objectId === context.current ? "，最近的一件" : ""}）` : ""}`.slice(0, 200)),
        names: context.items.slice(0, 40).map((it) => it.name.slice(0, 200)),
        targets: targetNames(context),
      }),
    });
    if (res.ok) {
      const reading = (await res.json()) as Reading;
      const meant = reading.action === "chat" ? null : fromReading(reading, context, messages.findLast((m) => m.role === "user")?.text ?? "");
      if (meant) return meant;
      const text = reading.reply.trim();
      if (text && !CLAIMS.test(text)) {
        const offered = out.pending ? out.choices : offers(text, context);
        return { type: "say", text, choices: offered.length ? offered : out.choices, pending: out.pending };
      }
    }
  } catch {
    // The rules answer.
  }
  return out.guess ?? { type: "say", text: out.text, choices: out.choices, pending: out.pending };
}

type Reply = Pick<ChatMessage, "text" | "status" | "choices" | "placed"> & { pending?: Pending | null };

/** No free spot: where it does fit, or that the whole room has none. */
function noRoom(task: Task, rest: Task[], name: string, size: string, where: string, result: PlacementResult): Reply {
  const choices = (result.alternatives ?? []).map(checkedPlace);
  const why = `${where}放不下${name}${size}：空間不夠，或被其他家具擋住。`;
  if (!choices.length) {
    const everywhere = where === "這個房間" ? `我找遍了，這個房間沒有放得下${name}${size}的空位。` : `${why}其他地方我也找過了，這個房間目前沒有放得下它的空位。`;
    return { status: "error", text: everywhere, choices: [EXAMPLES[0]], pending: null };
  }
  return {
    status: "error",
    text: `${why}這些地方放得下，要改放嗎？`,
    choices,
    pending: { ask: "place", tasks: [{ ...task, phrase: undefined, place: undefined, check: undefined }, ...rest], choices },
  };
}

/** Finds a spot for one task and puts the object there. */
async function carryOut(
  out: Extract<Outcome, { type: "run" | "model" }>,
  scene: SceneInfo,
  room: RoomInfo,
  onProgress: (text: string) => void,
): Promise<Reply> {
  const { task, rest } = out;
  const { sceneId, sceneOffset } = useViewerStore.getState();
  if (!sceneOffset) return { status: "error", text: "房間還在載入，請稍等一下再試。" };
  const moving = task.intent === "move" ? useObjectStore.getState().objects.find((o) => o.id === task.objectIds![0]) : undefined;
  if (task.intent === "move" && !moving) return { status: "error", text: "那件家具已經不在房間裡了。", pending: null };
  const item = getCatalogItem(moving?.catalogId ?? task.itemIds[0]);
  const name = nameOf(item);
  if (!item?.placementAsset) return { status: "error", text: `${name}還沒有實際尺寸，沒辦法自動擺放。`, pending: null };
  if (item.source.kind === "generated") await ensureGeneratedAsset(item, onProgress);

  onProgress(`正在幫${name}找位置…`);
  const { boxes, ids } = existingBoxes(sceneOffset, moving?.id ?? task.replace);
  let action: object | undefined;
  if (out.type === "run") {
    const targets = out.task.place.targets.flatMap((t): { kind: string; id: number }[] => {
      if (t.kind !== "placed") return [t];
      const id = ids.indexOf(t.id);
      return id < 0 ? [] : [{ kind: "placed", id }];
    });
    if (!targets.length) return { status: "error", text: "旁邊的那件家具已經不在房間裡了。", pending: null };
    action = { asset: item.placementAsset, relation: out.task.place.relation, targets };
  }
  const result = await runPlacement(scene.placementRoom!, {
    instruction: (out.type === "run" ? `把${name}放到${out.task.place.text}` : out.instruction).slice(0, 200),
    existing: boxes,
    assets: item.source.kind === "generated" ? [item.placementAsset] : [],
    action,
    suggest: true,
  });

  // The room may have changed while it was looking.
  const offset = useViewerStore.getState().sceneOffset;
  if (useViewerStore.getState().sceneId !== sceneId || !offset) {
    return { status: "error", text: "房間換掉了，所以這次沒有放。", pending: null };
  }
  const placedName = (id: string) => {
    const o = useObjectStore.getState().objects.find((p) => p.id === ids[Number(id.split(":")[1])]);
    return nameOf(getCatalogItem(o?.catalogId ?? ""));
  };
  const where = (category: string, id: number | string | undefined, relation: string) => {
    const kind = typeof id === "string" ? id.split(":")[0] : "object";
    if (kind === "wall") return "牆邊";
    return (kind === "placed" ? placedName(id as string) : targetName(category)) + (RELATION_NAMES[relation as Relation] ?? "旁邊");
  };

  const again = (text: string): Reply => {
    const next = advance([{ ...task, phrase: undefined, place: undefined, note: text }, ...rest], dialogContext(room));
    return next.type === "say" ? { ...next, status: "error" } : { status: "error", text, pending: null };
  };
  if (result.status === "no_verified_pose") {
    const tried = result.actions[result.actions.length - 1];
    const at = out.type === "run" ? out.task.place.text : where(tried.reference ?? "", tried.candidates[0]?.id, tried.relation ?? "");
    const size = item.dims ? `（${item.dims.map((v, i) => Math.round(v * (moving?.scale[[0, 2, 1][i]] ?? 1))).join(" × ")} 公分）` : "";
    return noRoom(task, rest, name, size, at, result);
  }
  if (result.status !== "success" || !result.accepted.length) {
    // Only the model's reading of a place can fail like this.
    const reference = result.actions[0]?.reference;
    if (result.status === "reference_not_found" && reference) return again(`這個房間裡沒有${categoryName(reference)}。`);
    if (result.status === "ambiguous_reference" && reference) return again(`這裡有好幾個${categoryName(reference)}，我不確定是哪一個。`);
    return again(out.type === "model" && out.place ? `我看不懂「${out.place}」是哪裡。` : "我沒聽懂是哪裡。");
  }

  const a = result.accepted[0];
  if (catalogItemForAsset(a.asset)?.id !== item.id) return again("我沒聽懂是哪裡。");
  const spot = where(a.reference, a.target_id, a.relation);
  // Where it went, to put something else there or to name it.
  const [kind, index] = typeof a.target_id === "string" ? a.target_id.split(":") : ["object", a.target_id];
  const target = kind === "placed" ? { kind: "placed" as const, id: ids[Number(index)] } : { kind: kind as "object", id: Number(index) };
  const place: Place = { targets: [target], relation: a.relation as Relation, text: spot };
  if (task.check) {
    const choices: Choice[] = [
      { label: "就放那裡", fill: { tasks: [{ ...task, check: undefined, question: undefined, note: undefined, phrase: undefined, place }] } },
    ];
    return { text: `放得下！${name}可以放在${spot}，要放嗎？`, choices, pending: { ask: "place", tasks: [], choices } };
  }
  const { add, update, select } = useObjectStore.getState();
  const replaced = task.replace ? useObjectStore.getState().objects.find((o) => o.id === task.replace) : undefined;
  if (replaced) useObjectStore.getState().remove(replaced.id);
  const position = toWorld(a.base_center, offset);
  const rotationY = wrapDegrees(a.pose.rotation[2]);
  const id = moving?.id ?? add(item.id, position);
  update(id, { position, rotationY, visible: true });
  lastChange = {
    sceneId,
    text: moving ? `${name}回到原本的位置。` : replaced ? `${nameOf(getCatalogItem(replaced.catalogId))}換回來了。` : `${name}拿掉了。`,
    undo: () => {
      if (moving) return update(id, { position: moving.position, rotationY: moving.rotationY, visible: moving.visible });
      useObjectStore.getState().remove(id);
      if (replaced) useObjectStore.setState((s) => ({ objects: [...s.objects, replaced] }));
    },
  };
  spots.set(id, { text: spot, place, position });
  select(id);
  focusObject(id);
  const guess = out.type === "model" && out.place ? `我猜「${out.place}」是指${spot}。` : "";
  const placed = [{ objectId: id, name, detail: `${spot} · 旋轉 ${Math.round(rotationY)}°` }];
  return {
    status: "success",
    text: `${task.note ?? ""}${guess}${replaced
      ? `換好了，${nameOf(getCatalogItem(replaced.catalogId))}換成${name}，在${spot}。`
      : moving
      ? say([`移好了，${name}在${spot}。`, `搬好了！${name}現在在${spot}。`])
      : say([`放好了，${name}在${spot}。`, `好了！${name}就在${spot}。`, `搞定，${name}放在${spot}了。`])}${kind === "wall" && a.back_to_wall === false ? "牆邊的空位不夠，背面沒辦法貼牆。" : ""}${a.blocks_door ? "這裡會擋到門口，要留意。" : ""}`,
    placed,
    choices: [
      UNDO,
      { label: "換個地方", fill: { relocate: id } },
      ...(task.existing ? [{ label: `再放一個${name}`, fill: { tasks: [{ intent: "place" as const, itemIds: [item.id] }] } }] : []),
    ],
    pending: null,
  };
}

/** Turns or shifts an object by hand, so to say: without looking for free space. */
function applyAdjust(id: string, adjust: Adjust) {
  if ("turn" in adjust) return turnObject(id, adjust.turn);
  if ("away" in adjust) {
    const { objects, update } = useObjectStore.getState();
    const self = objects.find((o) => o.id === id);
    const offset = useViewerStore.getState().sceneOffset;
    const mark = typeof adjust.away === "string"
      ? objects.find((o) => o.id === adjust.away)?.position
      : offset && toWorld([...adjust.away, 0], offset);
    if (!self || !mark) return;
    const [x, y, z] = self.position;
    const length = Math.hypot(x - mark[0], z - mark[2]) || 1;
    update(id, { position: [x + ((x - mark[0]) / length) * adjust.by, y, z + ((z - mark[2]) / length) * adjust.by] });
    return;
  }
  const { shift, by } = adjust;
  if (shift === "floor") return liftObject(id, -Infinity);
  if (shift === "up" || shift === "down") return liftObject(id, shift === "up" ? by : -by);
  const { objects, update } = useObjectStore.getState();
  const position = objects.find((o) => o.id === id)?.position;
  if (!position) return;
  const [x, z] = getHeading();
  const [dx, dz] = { forward: [x, z], back: [-x, -z], left: [z, -x], right: [-z, x] }[shift];
  update(id, { position: [position[0] + dx * by, position[1], position[2] + dz * by] });
}

/** The room talked about last: small talk may mention it, but isn't worth recognizing a room for. */
let known: { room: RoomInfo; sceneId: string } | null = null;
/** The question being asked, and the scan it is about. */
let asking: { pending: Pending; sceneId: string } | null = null;

export const usePlacementChat = create<State>()((set, get) => ({
  messages: [
    msg({
      role: "assistant",
      text: "想放什麼家具、放在哪裡？例如「把狗放到床旁邊」，或只說「我想放衣櫃」，我會再問你。",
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

  send: async (input) => {
    const text = (typeof input === "string" ? input : input.label).trim();
    if (!text || get().busy) return;
    const { sceneId } = useViewerStore.getState();
    const scene = getScene(sceneId);
    let reply = msg({ role: "assistant", text: "…", status: "pending" });
    set((s) => ({ messages: [...s.messages, msg({ role: "user", text }), reply], busy: true }));
    const patchReply = (patch: Partial<ChatMessage>) =>
      set((s) => ({ messages: s.messages.map((m) => (m.id === reply.id ? { ...m, ...patch } : m)) }));
    const answer = ({ pending, ...patch }: Reply) => {
      if (pending !== undefined) asking = pending && { pending, sceneId };
      patchReply({ status: undefined, ...patch });
    };
    const needsRoom = () => {
      if (scene.placementRoom) return false;
      answer({
        status: "error",
        text: `這個房間還不能用 AI 擺放。請到 Scene → Scans 換成 ${getScene(DEFAULT_SCENE_ID).name}。`,
        pending: null,
      });
      return true;
    };

    try {
      if (useGeneratedFurniture.getState().service !== "online") {
        await useGeneratedFurniture.getState().refresh().catch(() => undefined);
      }
      let room: RoomInfo | null = null;
      const pending = asking?.sceneId === sceneId ? asking.pending : null;
      const request = typeof input === "string" ? text : input.fill;
      let out = decide(request, pending, dialogContext(null));
      const loadRoom = async () => {
        room ??= await ensurePlacementRoom(scene, scene.placementRoom!, (t) => patchReply({ text: t }));
        known = { room, sceneId };
        return room;
      };
      if (out.type === "need-room") {
        if (needsRoom()) return;
        out = decide(request, pending, dialogContext(await loadRoom()));
      }

      for (;;) {
        if (out.type === "say") {
          answer(out);
          return;
        }
        if (out.type === "chat") {
          room ??= known?.sceneId === sceneId ? known.room : null;
          // The user's own room takes a while the first time: only when it turns out to be needed.
          if (!room && scene.placementRoom && !scene.local) await loadRoom();
          const read = await readMessage(out, get().messages, room);
          if (read.type === "need-room") {
            if (needsRoom()) return;
            out = await readMessage(out, get().messages, await loadRoom());
          } else out = read;
          continue;
        }
        if (out.type === "undo") {
          if (lastChange?.sceneId === sceneId) {
            lastChange.undo();
            answer({ text: `復原了，${lastChange.text}`, pending: null });
            lastChange = null;
          } else answer({ text: "沒有可以復原的動作。", pending: null });
          return;
        }
        if (out.type === "adjust") {
          const { objectIds, adjust } = out;
          const before = useObjectStore.getState().objects.filter((o) => objectIds.includes(o.id));
          if (!before.length) {
            answer({ text: "那件家具已經不在房間裡了。", pending: null });
            return;
          }
          before.forEach((o) => applyAdjust(o.id, adjust));
          const names = before.map((o) => nameOf(getCatalogItem(o.catalogId))).join("、");
          lastChange = {
            sceneId,
            text: `${names}回到原本的樣子。`,
            undo: () => before.forEach((o) => useObjectStore.getState().update(o.id, { position: o.position, rotationY: o.rotationY })),
          };
          useObjectStore.getState().select(before[0].id);
          const grounded = "shift" in adjust && ["down", "floor"].includes(adjust.shift) && before.every((o) => o.position[1] <= 0);
          const again: Choice = { label: "再一次", fill: { adjust, objectIds } };
          answer({
            status: "success",
            text: grounded ? `${names}已經在地上了。` : adjustText(names, adjust),
            choices: "shift" in adjust && adjust.shift === "floor" ? [UNDO] : [again, UNDO],
            pending: null,
          });
          return;
        }
        if (out.type === "remove") {
          const ids = out.objectIds;
          const { objects, remove } = useObjectStore.getState();
          const gone: PlacedObject[] = objects.filter((o) => ids.includes(o.id));
          const names = gone.map((o) => nameOf(getCatalogItem(o.catalogId)));
          if (!names.length) {
            answer({ text: "那件家具已經不在房間裡了。", pending: null });
            return;
          }
          const what = names.join("、");
          lastChange = {
            sceneId,
            text: `${what}放回來了。`,
            undo: () => useObjectStore.setState((s) => ({ objects: [...s.objects, ...gone] })),
          };
          ids.forEach(remove);
          answer({ status: "success", text: say([`刪掉了：${what}。`, `好，${what}拿掉了。`]), choices: [UNDO], pending: null });
          return;
        }
        if (out.type === "need-room") throw new Error("the room is unknown");

        if (needsRoom()) return;
        const { rest } = out;
        const current = await loadRoom();
        const done = await carryOut(out, scene, current, (t) => patchReply({ text: t }));
        answer(done);
        if (done.status !== "success") return;
        if (!rest.length) {
          closeMobileSheet();
          return;
        }
        // The next of several gets a reply of its own.
        reply = msg({ role: "assistant", text: "…", status: "pending" });
        set((s) => ({ messages: [...s.messages, reply] }));
        out = advance(rest, dialogContext(current));
      }
    } catch (e) {
      const detail = e instanceof Error ? e.message : String(e);
      // The question stays open, so the same answer can be tried again.
      answer({ status: "error", text: `擺放服務出了問題：${detail}` });
      void get().checkService();
    } finally {
      set({ busy: false });
    }
  },
}));
