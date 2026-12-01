/**
 * Room scans served from public/scene (a symlink to ../../scene). Each scan
 * lives in its own folder: scene/<id>/<id>.ply, plus the module A hand-off
 * files (quality.json, scale.json) when the pipeline wrote them.
 *
 * All scans are in meters, right-handed and Z-up, with a per-vertex
 * `inferred` flag: 0 = measured, 1 = flat patch, 2 = smooth (Poisson) fill.
 */

export type SceneInfo = {
  id: string;
  /** File name shown in the UI. */
  name: string;
  url: string;
  /** Display mesh (scripts/build_meshes.py); may be missing. */
  meshUrl: string;
  points: number;
  /** File size in MB. */
  sizeMB: number;
  /** Whether the scan has inferred (hole-filling) points to hide. */
  hasInferred: boolean;
  /** Folder URL of quality.json / scale.json, if the scan has them. */
  reportDir: string | null;
  /**
   * Module C room id when the service has a SpatialLM cache for this exact
   * PLY, so chat instructions can place objects in it.
   */
  placementRoom: string | null;
  /**
   * Demo stand-in for Module A (video → room reconstruction, not in this
   * repository): the scan stays hidden until a scan video is uploaded, then
   * "comes out of" it (see UploadScan).
   */
  fromUpload: boolean;
};

function scene(
  id: string,
  points: number,
  sizeMB: number,
  hasInferred: boolean,
  hasReport: boolean,
  placementRoom: string | null = null,
  fromUpload = false,
): SceneInfo {
  return {
    id,
    name: `${id}.ply`,
    url: `/scene/${id}/${id}.ply`,
    meshUrl: `/scene/${id}/${id}.mesh.glb`,
    points,
    sizeMB,
    hasInferred,
    reportDir: hasReport ? `/scene/${id}` : null,
    placementRoom,
    fromUpload,
  };
}

export const SCENES: SceneInfo[] = [
  // Module C's bundled room (scene/module_c_demo -> module_c/examples/room/points/room_filled.ply):
  // its SpatialLM layout ships with Module C, so AI placement works here
  // without a GPU. Only rooms Module C knows are listed (others can't be demoed).
  scene("module_c_demo", 171_471, 2.6, true, false, "demo"),
  // The same bedroom, scanned densely; its layout.txt is SpatialLM's (Module C,
  // pipeline/run.py scan), registered in Module C as room "room_dense".
  // Shown as the reconstruction of an uploaded scan video (demo; see fromUpload).
  scene("room_dense", 774_872, 12.4, true, false, "room_dense", true),
];

/** The scan AI placement points people to when the open one has no Module C room. */
export const PLACEMENT_SCENE_ID = "module_c_demo";

/** The scan with this id, or null (none chosen yet: an empty canvas). */
export function getScene(id: string | null): SceneInfo | null {
  return SCENES.find((s) => s.id === id) ?? null;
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
