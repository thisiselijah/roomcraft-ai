import { create } from "zustand";

export type Vec3 = [number, number, number];

/** A catalog object placed in the room (world coordinates, Y-up, meters). */
export type PlacedObject = {
  id: string;
  catalogId: string;
  /** Base center of the object; y = 0 is the floor. */
  position: Vec3;
  /** Rotation about the vertical axis, in degrees (-180, 180]. */
  rotationY: number;
  /** Scale along the object's own x, y, z (1 = the PLY's size). */
  scale: Vec3;
  /**
   * Per-part edits, keyed by the PLY's object_id (Module B parts, or the
   * instances of a multi-object result). Parts without an entry are unchanged.
   */
  parts: Record<number, PartTransform>;
  visible: boolean;
  locked: boolean;
};

/** A part's edit relative to where it sits in the PLY, about its own center. */
export type PartTransform = {
  /** Offset in meters, in the object's frame. */
  position: Vec3;
  /** Euler XYZ, degrees. */
  rotation: Vec3;
  scale: Vec3;
  visible: boolean;
};

export const IDENTITY_PART: PartTransform = {
  position: [0, 0, 0],
  rotation: [0, 0, 0],
  scale: [1, 1, 1],
  visible: true,
};

type ObjectsState = {
  objects: PlacedObject[];
  selectedId: string | null;
  /** Selected part (object_id) of the selected object, if any. */
  selectedPart: number | null;
  /** Places a catalog object and selects it. Returns its id. */
  add: (catalogId: string, position: Vec3) => string;
  update: (id: string, patch: Partial<Omit<PlacedObject, "id" | "catalogId">>) => void;
  remove: (id: string) => void;
  select: (id: string | null) => void;
  selectPart: (part: number | null) => void;
  /** Merges a part edit (creating it from the identity). */
  updatePart: (id: string, part: number, patch: Partial<PartTransform>) => void;
  resetParts: (id: string) => void;
  /** Removes every object (e.g. when switching to another room scan). */
  clear: () => void;
};

let nextId = 1;

/** Wraps degrees to (-180, 180]. */
export function wrapDegrees(deg: number): number {
  const d = ((((deg + 180) % 360) + 360) % 360) - 180;
  return d === -180 ? 180 : d;
}

/** Objects placed in the scene, shared between the UI panels and the canvas. */
export const useObjectStore = create<ObjectsState>()((set) => ({
  objects: [],
  selectedId: null,
  selectedPart: null,
  add: (catalogId, position) => {
    const id = `obj-${nextId++}`;
    set((s) => ({
      objects: [
        ...s.objects,
        { id, catalogId, position, rotationY: 0, scale: [1, 1, 1], parts: {}, visible: true, locked: false },
      ],
      selectedId: id,
      selectedPart: null,
    }));
    return id;
  },
  update: (id, patch) =>
    set((s) => ({ objects: s.objects.map((o) => (o.id === id ? { ...o, ...patch } : o)) })),
  remove: (id) =>
    set((s) => ({
      objects: s.objects.filter((o) => o.id !== id),
      selectedId: s.selectedId === id ? null : s.selectedId,
      selectedPart: s.selectedId === id ? null : s.selectedPart,
    })),
  select: (selectedId) => set((s) => ({ selectedId, selectedPart: selectedId === s.selectedId ? s.selectedPart : null })),
  selectPart: (selectedPart) => set({ selectedPart }),
  updatePart: (id, part, patch) =>
    set((s) => ({
      objects: s.objects.map((o) =>
        o.id === id ? { ...o, parts: { ...o.parts, [part]: { ...(o.parts[part] ?? IDENTITY_PART), ...patch } } } : o,
      ),
    })),
  resetParts: (id) => set((s) => ({ objects: s.objects.map((o) => (o.id === id ? { ...o, parts: {} } : o)) })),
  clear: () => set({ objects: [], selectedId: null, selectedPart: null }),
}));
