import { Plane, Vector3 } from "three";

/**
 * The room's cutaway: a world-space clipping plane keeping y ≤ height (the
 * floor is at y = 0; set just under the ceiling, so the ceiling is hidden and
 * the walls stay), applied to the room scan only, so furniture stays whole.
 * Always present (far away when off), so toggling never recompiles shaders.
 * Needs renderer.localClippingEnabled.
 */
export const ROOM_CLIP_PLANES = [new Plane(new Vector3(0, -1, 0), 1e9)];

/** Height in meters above the floor, or null for no cutaway. */
export function setRoomCutaway(height: number | null) {
  ROOM_CLIP_PLANES[0].constant = height ?? 1e9;
}
