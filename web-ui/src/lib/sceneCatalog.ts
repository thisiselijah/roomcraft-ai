import { toSceneInfo, useLocalRooms } from "@/store/localRooms";

/**
 * Room scans: the bundled ones below, served from public/scene (a symlink to ../../scene). Each scan
 * lives in its own folder: scene/<id>/<id>.ply, plus the module A hand-off
 * files (quality.json, scale.json) when the pipeline wrote them.
 *
 * All scans are in meters, right-handed and Z-up, with a per-vertex
 * `inferred` flag: 0 = measured, 1 = flat patch, 2 = smooth (Poisson) fill.
 *
 * The user's own rooms, kept in this browser, join them (store/localRooms.ts).
 */

export type SceneInfo = {
  id: string;
  /** File name shown in the UI. */
  name: string;
  url: string;
  points: number;
  /** File size in MB. */
  sizeMB: number;
  /** Whether the scan has inferred (hole-filling) points to hide. */
  hasInferred: boolean;
  /** Folder URL of quality.json / scale.json, if the scan has them. */
  reportDir: string | null;
  /** The same reports, when the scan carries them itself (local rooms). */
  report?: { quality: SceneQuality | null; scale: SceneScale | null };
  /**
   * Module C room id for this exact PLY, so chat instructions can place
   * objects in it. Built on first use (store/placementChat.ts).
   */
  placementRoom: string | null;
  /**
   * Kept on this computer, not under scene/: Module B can't export it, and
   * Module C is sent a reduced copy (lib/ply.ts) to build placementRoom from.
   */
  local?: boolean;
};

function scene(
  id: string,
  points: number,
  sizeMB: number,
  hasInferred: boolean,
  hasReport: boolean,
  placementRoom: string | null = null,
): SceneInfo {
  return {
    id,
    name: `${id}.ply`,
    url: `/scene/${id}/${id}.ply`,
    points,
    sizeMB,
    hasInferred,
    reportDir: hasReport ? `/scene/${id}` : null,
    placementRoom,
  };
}

export const SCENES: SceneInfo[] = [
  // Its layout (scene/room_filled/layout.txt) lets Module C build the placement room without a GPU.
  scene("room_filled", 158_955, 2.4, true, true, "room_filled"),
  scene("room_fused", 1_724_393, 26.3, false, false),
  // Module C's bundled room (scene/module_c_demo -> module_c/examples/room/points/room_filled.ply).
  // Another reconstruction of the room_filled bedroom; its SpatialLM layout
  // ships with Module C, so AI placement works here without a GPU.
  scene("module_c_demo", 171_471, 2.6, true, false, "demo"),
];

export const DEFAULT_SCENE_ID = SCENES[0].id;

/** The user's rooms in this browser, newest first. */
export function localScenes(): SceneInfo[] {
  return useLocalRooms.getState().rooms.map(toSceneInfo);
}

export function getScene(id: string): SceneInfo {
  return SCENES.find((s) => s.id === id) ?? localScenes().find((s) => s.id === id) ?? SCENES[0];
}

/** module A quality.json (only the fields the UI shows). */
export type SceneQuality = {
  overall: string;
  grades: Record<string, string>;
  metrics: { consistency_cm?: number; coverage_pct?: number; floor_sd_cm?: number };
  hints?: string[];
};

/** module A scale.json (only the fields the UI shows). */
export type SceneScale = {
  method: string;
  note?: string;
  extent_m?: { x: number; y: number; z: number };
};
