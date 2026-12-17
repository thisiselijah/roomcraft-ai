import { useObjectStore, wrapDegrees } from "@/store/objects";

const MAX_HEIGHT = 5;
/**
 * A base height within reach: from the floor (0) up, in meters. An object the AI
 * placed can stand slightly below 0, on the scanned floor; that is low enough too.
 */
export const clampHeight = (y: number, from: number) => Math.min(MAX_HEIGHT, Math.max(Math.min(0, from), y));

const find = (id: string) => useObjectStore.getState().objects.find((o) => o.id === id);

/** Turns an object about its vertical axis; positive is to the left (counterclockwise from above). */
export function turnObject(id: string, degrees: number) {
  const o = find(id);
  if (o) useObjectStore.getState().update(id, { rotationY: wrapDegrees(o.rotationY + degrees) });
}

/** Raises or lowers an object, down to the floor at most. */
export function liftObject(id: string, meters: number) {
  const o = find(id);
  if (!o) return;
  const [x, y, z] = o.position;
  useObjectStore.getState().update(id, { position: [x, clampHeight(y + meters, y), z] });
}
