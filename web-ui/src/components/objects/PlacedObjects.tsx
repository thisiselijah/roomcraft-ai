"use client";

import { Suspense, useEffect, useMemo } from "react";
import { useLoader, useThree, type ThreeEvent } from "@react-three/fiber";
import { BoxGeometry, EdgesGeometry, PerspectiveCamera, Plane, Raycaster, Vector2, Vector3, type BufferGeometry } from "three";
import { PLYLoader } from "three/addons/loaders/PLYLoader.js";
import { makeDisplayGeometry, toYUpWithMatrix } from "@/lib/displayGeometry";
import { usePointAnalysis } from "@/lib/usePointAnalysis";
import { useCatalogItem, type CatalogItem } from "@/lib/objectCatalog";
import { clampHeight, liftObject } from "@/lib/adjustObject";
import { focusObject } from "@/lib/focusObject";
import {
  endObjectDrag,
  getObjectDrag,
  setDropPointProvider,
  setHeadingProvider,
  startObjectDrag,
} from "@/lib/objectInteraction";
import { useObjectStore, wrapDegrees, type PartTransform, type PlacedObject, type Vec3 } from "@/store/objects";
import { analyzeParts, partMatrix, usePartsInfo } from "@/lib/objectParts";
import { isEditableFocused } from "@/components/FlyControls";
import PointSplats from "@/components/PointSplats";
import LoadBoundary from "@/components/LoadBoundary";

/** Farthest a new object is dropped along the view ray, in meters. */
const MAX_DROP_DISTANCE = 6;
/** Distance ahead used when the view ray doesn't reach the floor. */
const FALLBACK_DROP_DISTANCE = 2.5;
/** Max distance from the camera an object can be dragged to, in meters. */
const MAX_DRAG_DISTANCE = 30;
const DEG = Math.PI / 180;

/** All placed objects, plus the drop-point, drag and hotkey handlers. */
export default function PlacedObjects() {
  const objects = useObjectStore((s) => s.objects);
  return (
    <>
      <DropPoint />
      <DragController />
      <Hotkeys />
      {objects.map((o) => (
        <LoadBoundary key={o.id}>
          <Suspense fallback={null}>
            <PlacedObjectView object={o} />
          </Suspense>
        </LoadBoundary>
      ))}
    </>
  );
}

function PlacedObjectView({ object }: { object: PlacedObject }) {
  // A generated item can disappear (deleted, or the service is offline).
  const item = useCatalogItem(object.catalogId);
  return item ? <PlacedObjectPoints object={object} item={item} /> : null;
}

/**
 * One placed object. Its PLY is split by object_id into parts (Module B's
 * cabinet body / drawers / doors, or the instances of a multi-object photo),
 * each drawn under its own transform so it can be moved, rotated and scaled.
 * The frame offset puts the object's base center at its origin.
 */
function PlacedObjectPoints({ object, item }: { object: PlacedObject; item: CatalogItem }) {
  const loaded = useLoader(PLYLoader, item.url, (loader) =>
    loader.setCustomPropertyNameMapping({ srgb: ["red", "green", "blue"], objectId: ["object_id"] }),
  );
  const { display, info, geometries } = useMemo(() => {
    const base = makeDisplayGeometry(loaded);
    // Module C-calibrated asset: to meters, upright, then Z-up -> Y-up.
    const display = item.sourceToCanonical ? toYUpWithMatrix(base, item.sourceToCanonical) : base;
    const ids = loaded.getAttribute("objectId")?.array ?? null;
    return { display, ...analyzeParts(display, ids) };
  }, [loaded, item.sourceToCanonical]);
  useEffect(
    () => () => {
      for (const g of geometries.values()) if (g !== display) g.dispose();
      display.dispose();
    },
    [display, geometries],
  );
  const setInfo = usePartsInfo((s) => s.set);
  useEffect(() => setInfo(item.id, info), [item.id, info, setInfo]);

  const selected = useObjectStore((s) => s.selectedId === object.id);
  const selectedPart = useObjectStore((s) => (s.selectedId === object.id ? s.selectedPart : null));
  const select = useObjectStore((s) => s.select);
  const [w, h, d] = info.size;

  const onPointerDown = (e: ThreeEvent<PointerEvent>) => {
    if (e.button !== 0 || !e.nativeEvent.isPrimary) return; // a second finger moves the camera
    e.stopPropagation();
    select(object.id);
    if (object.locked) return;
    const base = new Vector3(...object.position).project(e.camera);
    if (base.z > 1) return; // base point behind the camera
    startObjectDrag({
      id: object.id,
      ndcOffsetX: base.x - e.pointer.x,
      ndcOffsetY: base.y - e.pointer.y,
      lift: e.nativeEvent.shiftKey ? { clientY: e.nativeEvent.clientY, height: object.position[1] } : undefined,
    });
    document.body.style.cursor = "grabbing";
  };

  const part = selectedPart === null ? null : info.parts.find((p) => p.objectId === selectedPart);
  return (
    <group
      position={object.position}
      rotation={[0, object.rotationY * DEG, 0]}
      scale={object.scale}
      visible={object.visible}
    >
      <group position={info.frameOffset}>
        {info.parts.map((p) => (
          <PartPoints
            key={p.objectId}
            geometry={geometries.get(p.objectId)!}
            center={p.center}
            transform={object.parts[p.objectId]}
          />
        ))}
        {part && (
          <group matrix={partMatrix(part.center, object.parts[part.objectId])} matrixAutoUpdate={false}>
            <SelectionBox size={part.size} center={part.center} color="#fbbf24" />
          </group>
        )}
      </group>
      {object.visible && (
        // Invisible bounding box used for picking (cheaper than raycasting points).
        <mesh
          visible={false}
          position={[0, h / 2, 0]}
          onPointerDown={onPointerDown}
          onPointerOver={(e) => {
            e.stopPropagation();
            if (!getObjectDrag()) document.body.style.cursor = object.locked ? "pointer" : "grab";
          }}
          onPointerOut={() => {
            if (!getObjectDrag()) document.body.style.cursor = "";
          }}
        >
          <boxGeometry args={[w, h, d]} />
        </mesh>
      )}
      {selected && <SelectionBox size={info.size} center={[0, h / 2, 0]} />}
    </group>
  );
}

function PartPoints({
  geometry,
  center,
  transform,
}: {
  geometry: BufferGeometry;
  center: Vec3;
  transform: PartTransform | undefined;
}) {
  const analysis = usePointAnalysis(geometry);
  const matrix = useMemo(() => partMatrix(center, transform), [center, transform]);
  if (transform && !transform.visible) return null;
  return (
    <group matrix={matrix} matrixAutoUpdate={false}>
      <PointSplats geometry={geometry} analysis={analysis} />
    </group>
  );
}

function SelectionBox({ size, center, color = "#818cf8" }: { size: Vec3; center: Vec3; color?: string }) {
  const geometry = useMemo(() => {
    const box = new BoxGeometry(...size);
    const edges = new EdgesGeometry(box);
    box.dispose();
    return edges;
  }, [size]);
  useEffect(() => () => geometry.dispose(), [geometry]);
  return (
    <lineSegments geometry={geometry} position={center} renderOrder={1}>
      <lineBasicMaterial color={color} depthTest={false} transparent opacity={0.9} toneMapped={false} />
    </lineSegments>
  );
}

/** Tells "Add to scene" where the camera is looking on the floor, and the chat which way is left. */
function DropPoint() {
  const getState = useThree((s) => s.get);
  useEffect(() => {
    const dir = new Vector3();
    setDropPointProvider(() => {
      const { camera } = getState();
      const p = camera.position;
      camera.getWorldDirection(dir);
      const t = dir.y < -1e-3 ? -p.y / dir.y : Infinity;
      if (t > 0 && t <= MAX_DROP_DISTANCE) return [p.x + dir.x * t, 0, p.z + dir.z * t];
      // Looking level or up: drop it a little ahead, on the floor.
      const hLen = Math.hypot(dir.x, dir.z) || 1;
      return [
        p.x + (dir.x / hLen) * FALLBACK_DROP_DISTANCE,
        0,
        p.z + (dir.z / hLen) * FALLBACK_DROP_DISTANCE,
      ];
    });
    setHeadingProvider(() => {
      getState().camera.getWorldDirection(dir);
      const length = Math.hypot(dir.x, dir.z) || 1;
      return [dir.x / length, dir.z / length];
    });
    return () => {
      setDropPointProvider(null);
      setHeadingProvider(null);
    };
  }, [getState]);
  return null;
}

/** Moves the dragged object so the grabbed point follows the cursor. */
function DragController() {
  const getState = useThree((s) => s.get);
  useEffect(() => {
    const { gl } = getState();
    const dom = gl.domElement;
    const raycaster = new Raycaster();
    const ndc = new Vector2();
    const basePlane = new Plane(new Vector3(0, 1, 0), 0);
    const hit = new Vector3();

    const onPointerMove = (e: PointerEvent) => {
      const drag = getObjectDrag();
      if (!drag || !e.isPrimary) return;
      const rect = dom.getBoundingClientRect();
      ndc.set(
        ((e.clientX - rect.left) / rect.width) * 2 - 1 + drag.ndcOffsetX,
        -((e.clientY - rect.top) / rect.height) * 2 + 1 + drag.ndcOffsetY,
      );
      const { objects, update } = useObjectStore.getState();
      const obj = objects.find((o) => o.id === drag.id);
      if (!obj) return;
      const { camera } = getState();
      if (drag.lift) {
        // Meters per pixel at the object's distance.
        const distance = camera.position.distanceTo(hit.set(...obj.position));
        const fov = camera instanceof PerspectiveCamera ? camera.fov : 50;
        const scale = (2 * distance * Math.tan((fov * DEG) / 2)) / rect.height;
        const height = clampHeight(drag.lift.height + (drag.lift.clientY - e.clientY) * scale, obj.position[1]);
        update(drag.id, { position: [obj.position[0], height, obj.position[2]] });
        return;
      }
      raycaster.setFromCamera(ndc, camera);
      // Move the base point on the horizontal plane at its own height (the
      // floor unless Y was edited). Ignore rays above or near the horizon,
      // where the hit runs off to infinity.
      basePlane.constant = -obj.position[1];
      if (!raycaster.ray.intersectPlane(basePlane, hit)) return;
      if (hit.distanceTo(raycaster.ray.origin) > MAX_DRAG_DISTANCE) return;
      update(drag.id, { position: [hit.x, obj.position[1], hit.z] });
    };
    const onPointerUp = () => {
      if (!getObjectDrag()) return;
      endObjectDrag();
      document.body.style.cursor = "";
    };

    dom.addEventListener("pointermove", onPointerMove);
    window.addEventListener("pointerup", onPointerUp);
    window.addEventListener("pointercancel", onPointerUp);
    return () => {
      dom.removeEventListener("pointermove", onPointerMove);
      window.removeEventListener("pointerup", onPointerUp);
      window.removeEventListener("pointercancel", onPointerUp);
      endObjectDrag();
    };
  }, [getState]);
  return null;
}

/** R rotates the selection 90°, Page Up/Down raises and lowers it, Delete/Backspace removes it, Esc deselects, F focuses it. */
function Hotkeys() {
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (isEditableFocused() || e.metaKey || e.ctrlKey || e.altKey) return;
      const { objects, selectedId, update, remove, select } = useObjectStore.getState();
      const obj = objects.find((o) => o.id === selectedId);
      if (!obj) return;
      if (e.code === "KeyR" && !obj.locked) {
        update(obj.id, { rotationY: wrapDegrees(obj.rotationY + (e.shiftKey ? -90 : 90)) });
      } else if ((e.code === "PageUp" || e.code === "PageDown") && !obj.locked) {
        e.preventDefault();
        liftObject(obj.id, e.code === "PageUp" ? 0.05 : -0.05);
      } else if ((e.code === "Delete" || e.code === "Backspace") && !obj.locked) {
        e.preventDefault();
        remove(obj.id);
      } else if (e.code === "Escape") {
        select(null);
      } else if (e.code === "KeyF") {
        focusObject(obj.id);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);
  return null;
}
