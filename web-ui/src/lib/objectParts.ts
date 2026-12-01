import { create } from "zustand";
import { BufferAttribute, BufferGeometry, Euler, Matrix4, Vector3 } from "three";
import type { CatalogItem } from "@/lib/objectCatalog";
import { IDENTITY_PART, type PartTransform, type PlacedObject, type Vec3 } from "@/store/objects";

/**
 * Parts of a furniture point cloud: Module B writes one object_id per part
 * (cabinet body, each drawer, …) or per instance of a multi-object photo, so
 * every part can be moved, rotated and scaled on its own.
 */

export type PartInfo = {
  objectId: number;
  /** Bounding-box center and size in the object's display frame (Y-up). */
  center: Vec3;
  size: Vec3;
  count: number;
};

export type ObjectGeometryInfo = {
  /** Shift that puts the object's base center at its origin. */
  frameOffset: Vec3;
  size: Vec3;
  parts: PartInfo[];
};

/** Geometry facts per catalog item, filled in when its PLY has loaded. */
export const usePartsInfo = create<{
  byCatalogId: Record<string, ObjectGeometryInfo>;
  set: (catalogId: string, info: ObjectGeometryInfo) => void;
}>()((set) => ({
  byCatalogId: {},
  set: (catalogId, info) => set((s) => ({ byCatalogId: { ...s.byCatalogId, [catalogId]: info } })),
}));

function bounds(p: ArrayLike<number>, indices?: Uint32Array): { min: Vec3; max: Vec3 } {
  const min: Vec3 = [Infinity, Infinity, Infinity];
  const max: Vec3 = [-Infinity, -Infinity, -Infinity];
  const n = indices ? indices.length : p.length / 3;
  for (let j = 0; j < n; j++) {
    const i = indices ? indices[j] : j;
    for (let k = 0; k < 3; k++) {
      const v = p[i * 3 + k];
      if (v < min[k]) min[k] = v;
      if (v > max[k]) max[k] = v;
    }
  }
  return { min, max };
}

/**
 * The object's frame (base center at the origin) and its parts, split by the
 * source PLY's object_id attribute (same point order as `display`).
 */
export function analyzeParts(
  display: BufferGeometry,
  objectIds: ArrayLike<number> | null,
): { info: ObjectGeometryInfo; geometries: Map<number, BufferGeometry> } {
  const position = display.getAttribute("position") as BufferAttribute;
  const p = position.array;
  const whole = bounds(p);
  const frameOffset: Vec3 = [
    -(whole.min[0] + whole.max[0]) / 2,
    -whole.min[1],
    -(whole.min[2] + whole.max[2]) / 2,
  ];
  const size: Vec3 = [whole.max[0] - whole.min[0], whole.max[1] - whole.min[1], whole.max[2] - whole.min[2]];

  // Group point indices by object_id.
  const groups = new Map<number, number[]>();
  const n = position.count;
  for (let i = 0; i < n; i++) {
    const id = objectIds ? Math.round(objectIds[i]) : 1;
    let list = groups.get(id);
    if (!list) groups.set(id, (list = []));
    list.push(i);
  }

  const geometries = new Map<number, BufferGeometry>();
  const parts: PartInfo[] = [];
  const color = display.getAttribute("color") as BufferAttribute | undefined;
  for (const [id, list] of [...groups.entries()].sort((a, b) => a[0] - b[0])) {
    const indices = Uint32Array.from(list);
    const b = bounds(p, indices);
    parts.push({
      objectId: id,
      center: [(b.min[0] + b.max[0]) / 2, (b.min[1] + b.max[1]) / 2, (b.min[2] + b.max[2]) / 2],
      size: [b.max[0] - b.min[0], b.max[1] - b.min[1], b.max[2] - b.min[2]],
      count: indices.length,
    });
    if (groups.size === 1) {
      geometries.set(id, display);
      break;
    }
    const geometry = new BufferGeometry();
    geometry.setAttribute("position", new BufferAttribute(gather(p, indices, 3, Float32Array), 3));
    if (color) {
      const src = color.array;
      const Ctor = src.constructor as new (n: number) => typeof src;
      geometry.setAttribute("color", new BufferAttribute(gather(src, indices, 3, Ctor), 3, color.normalized));
    }
    geometry.computeBoundingSphere();
    geometries.set(id, geometry);
  }
  return { info: { frameOffset, size, parts }, geometries };
}

function gather<T extends ArrayLike<number> & { [i: number]: number }>(
  src: ArrayLike<number>,
  indices: Uint32Array,
  stride: number,
  Ctor: new (n: number) => T,
): T {
  const out = new Ctor(indices.length * stride);
  for (let j = 0; j < indices.length; j++) {
    for (let k = 0; k < stride; k++) out[j * stride + k] = src[indices[j] * stride + k];
  }
  return out;
}

const DEG = Math.PI / 180;

/** Part matrix: offset, then rotate and scale about the part's own center. */
export function partMatrix(center: Vec3, t: PartTransform = IDENTITY_PART): Matrix4 {
  const pivot = new Vector3(...center);
  return new Matrix4()
    .makeTranslation(pivot.x + t.position[0], pivot.y + t.position[1], pivot.z + t.position[2])
    .multiply(
      new Matrix4().makeRotationFromEuler(
        new Euler(t.rotation[0] * DEG, t.rotation[1] * DEG, t.rotation[2] * DEG, "XYZ"),
      ),
    )
    .multiply(new Matrix4().makeScale(...t.scale))
    .multiply(new Matrix4().makeTranslation(-pivot.x, -pivot.y, -pivot.z));
}

/** Object matrix: base center at `position`, yaw, then scale. */
export function objectMatrix(o: PlacedObject): Matrix4 {
  return new Matrix4()
    .makeTranslation(...o.position)
    .multiply(new Matrix4().makeRotationY(o.rotationY * DEG))
    .multiply(new Matrix4().makeScale(...o.scale));
}

/** PLY coordinates -> the object's Y-up display frame (Module C-calibrated items). */
export function sourceMatrix(item: Pick<CatalogItem, "sourceToCanonical">): Matrix4 {
  if (!item.sourceToCanonical) return new Matrix4();
  const toCanonical = new Matrix4().fromArray(item.sourceToCanonical).transpose(); // row-major in
  const zUpToYUp = new Matrix4().set(1, 0, 0, 0, 0, 0, 1, 0, 0, -1, 0, 0, 0, 0, 0, 1);
  return zUpToYUp.multiply(toCanonical);
}

/** World (Y-up viewer) -> scan / room coordinates (Z-up): inverse of (x, z, -y) + offset. */
export function worldToRoom([ox, oy, oz]: Vec3): Matrix4 {
  return new Matrix4().set(1, 0, 0, -ox, 0, 0, -1, oz, 0, 1, 0, -oy, 0, 0, 0, 1);
}

/**
 * 4x4 from a part's PLY coordinates to the room's, as rendered:
 * room <- world <- object <- frame offset <- part edit <- source calibration.
 */
export function partToRoom(
  o: PlacedObject,
  item: CatalogItem,
  info: ObjectGeometryInfo,
  part: PartInfo,
  sceneOffset: Vec3,
): number[] {
  const m = worldToRoom(sceneOffset)
    .multiply(objectMatrix(o))
    .multiply(new Matrix4().makeTranslation(...info.frameOffset))
    .multiply(partMatrix(part.center, o.parts[part.objectId]))
    .multiply(sourceMatrix(item));
  return m.clone().transpose().toArray(); // row-major
}
