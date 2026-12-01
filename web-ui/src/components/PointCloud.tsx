"use client";

import { Suspense, useEffect, useMemo } from "react";
import { useLoader } from "@react-three/fiber";
import { PLYLoader } from "three/addons/loaders/PLYLoader.js";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { prepareDisplayScene, useMeshAvailable } from "@/lib/displayMesh";
import { ROOM_CLIP_PLANES, setRoomCutaway } from "@/lib/cutaway";
import { roomFootprint } from "@/lib/roomFootprint";
import { analyzeRoom } from "@/lib/roomAnalysis";
import { useViewerStore, type CameraView } from "@/store/viewer";
import { usePointAnalysis } from "@/lib/usePointAnalysis";
import { makeDisplayGeometry } from "@/lib/displayGeometry";
import PointSplats from "./PointSplats";

type Props = {
  url: string;
  /** Display mesh drawn instead of the points in "mesh" mode, when the file exists. */
  meshUrl?: string;
  /**
   * PointsMaterial.size override. Omit to derive it from the cloud's point
   * spacing (see lib/pointSize.ts).
   */
  pointSize?: number;
  /** Starting camera height above the floor, in meters. */
  eyeHeight?: number;
  /** Draw inferred (hole-filling) points too; false keeps measured ones only. */
  showInferred?: boolean;
};

/** Z-up scan -> Y-up world. */
const ROTATION: [number, number, number] = [-Math.PI / 2, 0, 0];
/**
 * The cutaway removes just the ceiling: everything this far below it is kept,
 * so the (filled, see scripts/build_meshes.py) walls show their full height.
 */
const CEILING_MARGIN_M = 0.12;

type V3 = [number, number, number];
/** Scan point -> world, given the scan -> world offset. */
const toWorld = (offset: V3, x: number, y: number, z: number): V3 => [x + offset[0], z + offset[1], -y + offset[2]];

export default function PointCloud({ url, meshUrl, pointSize, eyeHeight = 1.6, showInferred = true }: Props) {
  const renderMode = useViewerStore((s) => s.renderMode);
  const meshAvailable = useMeshAvailable(renderMode === "mesh" ? meshUrl : null);
  const drawMesh = renderMode === "mesh" && meshAvailable === true;
  // PLYLoader reads x/y/z and colors; the raw sRGB bytes are also kept as a
  // custom "srgb" attribute so colors can be decoded at 16-bit precision, and
  // the per-point "inferred" flag (0 = measured) is kept for filtering.
  const loaded = useLoader(PLYLoader, url, (loader) =>
    loader.setCustomPropertyNameMapping({ srgb: ["red", "green", "blue"], inferred: ["inferred"] }),
  );
  const geometry = useMemo(
    () => makeDisplayGeometry(loaded, { measuredOnly: !showInferred }),
    [loaded, showInferred],
  );
  useEffect(() => () => geometry.dispose(), [geometry]);

  // Floor height, horizontal center and an open interior viewpoint (~25 ms).
  // Uses all points so toggling inferred points doesn't move the room or camera.
  const room = useMemo(() => analyzeRoom(loaded.getAttribute("position").array), [loaded]);

  // Per-point spacing, normals and coverage radius (worker, a few seconds).
  // Plain points render until it's ready.
  // Not needed while a mesh is (or may be) drawn instead.
  const analysisState = usePointAnalysis(geometry, !(renderMode === "mesh" && meshAvailable !== false));
  const setAnalysis = useViewerStore((s) => s.setAnalysis);
  useEffect(() => {
    if (analysisState.status !== "ready") {
      setAnalysis({ status: analysisState.status });
      return;
    }
    const { features, ms } = analysisState.analysis;
    setAnalysis({
      status: "ready",
      ms,
      medianRadius: features.medianRadius,
      radiusOverSpacing: features.medianRadius / features.medianSpacing,
    });
  }, [analysisState, setAnalysis]);
  useEffect(() => () => setAnalysis({ status: "idle" }), [setAnalysis]);

  // The scan is Z-up; Three.js is Y-up. Points are rotated -90° about X,
  // (x, y, z) -> (x, z, -y), then the group centers the room horizontally and
  // puts the detected floor at y = 0. The cached geometry is never mutated.
  const offset = useMemo<[number, number, number]>(
    () => [-room.centerX, -room.floorZ, room.centerY],
    [room],
  );

  // Publish the scan -> world offset (used to place AI results in the room).
  const setSceneOffset = useViewerStore((s) => s.setSceneOffset);
  useEffect(() => {
    setSceneOffset(offset);
    return () => setSceneOffset(null);
  }, [offset, setSceneOffset]);

  // Floor footprint (for the overview) and the cutaway.
  const footprint = useMemo(() => roomFootprint(loaded.getAttribute("position").array), [loaded]);
  const cutaway = useViewerStore((s) => s.cutaway);
  useEffect(() => {
    setRoomCutaway(cutaway ? Math.max(1, room.ceilingZ - room.floorZ - CEILING_MARGIN_M) : null);
    return () => setRoomCutaway(null);
  }, [cutaway, room]);

  // Overview: oblique from above a corner, like Module C's Blender cutaway render.
  const setOverviewView = useViewerStore((s) => s.setOverviewView);
  useEffect(() => {
    const [cx, cy] = footprint.center;
    const e = Math.max(Math.hypot(footprint.size[0], footprint.size[1]), 1);
    setOverviewView({
      position: toWorld(offset, cx + 0.5 * e, cy - 0.37 * e, room.floorZ + 0.9 * e),
      target: toWorld(offset, cx, cy, room.floorZ + 0.45),
    });
    return () => setOverviewView(null);
  }, [footprint, room.floorZ, offset, setOverviewView]);

  // Publish the starting view in world coordinates for the camera controls.
  const setHomeView = useViewerStore((s) => s.setHomeView);
  useEffect(() => {
    const at = (x: number, y: number, z: number) => toWorld(offset, x, y, z);

    let view: CameraView;
    if (room.start) {
      const { x, y, dirX, dirY } = room.start;
      // Stay below the ceiling in low rooms.
      const eyeZ = room.floorZ + Math.min(eyeHeight, (room.ceilingZ - room.floorZ) * 0.6);
      // Look 3 m ahead, slightly downward.
      view = {
        position: at(x, y, eyeZ),
        target: at(x + dirX * 3, y + dirY * 3, eyeZ - 0.4),
      };
    } else {
      // No walkable floor (e.g. an object scan): fall back to an outside overview.
      const [minX, minY] = room.min;
      const [maxX, maxY, maxZ] = room.max;
      const extent = Math.max(maxX - minX, maxY - minY, maxZ - room.floorZ);
      const cx = room.centerX, cy = room.centerY;
      view = {
        position: at(cx + extent * 0.7, cy - extent * 0.8, room.floorZ + extent * 0.7),
        target: at(cx, cy, room.floorZ + (maxZ - room.floorZ) * 0.3),
      };
    }
    setHomeView(view);
    return () => setHomeView(null);
  }, [room, offset, eyeHeight, setHomeView]);

  const points = (
    <PointSplats
      geometry={geometry}
      analysis={analysisState}
      position={offset}
      rotation={ROTATION}
      pointSize={pointSize}
      clippingPlanes={ROOM_CLIP_PLANES}
    />
  );
  return (
    <>
      {drawMesh && meshUrl ? (
        // The points stay up while the mesh downloads.
        <Suspense fallback={points}>
          <RoomMesh url={meshUrl} position={offset} showInferred={showInferred} />
        </Suspense>
      ) : (
        points
      )}
    </>
  );
}


/**
 * The scan's display mesh, in the scan's own frame: placed exactly like the
 * points. Faces on inferred (hole-filling) points are the "inferred" node.
 */
function RoomMesh({
  url,
  position,
  showInferred,
}: {
  url: string;
  position: [number, number, number];
  showInferred: boolean;
}) {
  const gltf = useLoader(GLTFLoader, url);
  const scene = useMemo(() => prepareDisplayScene(gltf.scene, ROOM_CLIP_PLANES), [gltf]);
  useEffect(() => {
    const inferred = scene.getObjectByName("inferred");
    if (inferred) inferred.visible = showInferred;
  }, [scene, showInferred]);
  return (
    <group position={position}>
      <primitive object={scene} rotation={ROTATION} />
    </group>
  );
}
