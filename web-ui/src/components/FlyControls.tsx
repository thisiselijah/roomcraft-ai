"use client";

import { useEffect, useRef } from "react";
import { useFrame, useThree } from "@react-three/fiber";
import { useKeyboardControls, type KeyboardControlsEntry } from "@react-three/drei";
import { Euler, PerspectiveCamera, Vector3 } from "three";
import { useViewerStore } from "@/store/viewer";
import { endObjectDrag, getObjectDrag } from "@/lib/objectInteraction";

export type MoveAction =
  | "forward"
  | "backward"
  | "left"
  | "right"
  | "up"
  | "down"
  | "sprint";

/** Key bindings, by KeyboardEvent.code so they work regardless of keyboard layout / IME. */
export const moveKeyMap: KeyboardControlsEntry<MoveAction>[] = [
  { name: "forward", keys: ["KeyW", "ArrowUp"] },
  { name: "backward", keys: ["KeyS", "ArrowDown"] },
  { name: "left", keys: ["KeyA", "ArrowLeft"] },
  { name: "right", keys: ["KeyD", "ArrowRight"] },
  { name: "up", keys: ["KeyE", "Space"] },
  { name: "down", keys: ["KeyQ"] },
  { name: "sprint", keys: ["ShiftLeft", "ShiftRight"] },
];

type Props = {
  /** Point the camera looks at on mount, until the scan's home view is known. */
  initialTarget?: [number, number, number];
  /** Keyboard movement speed in meters per second. */
  speed?: number;
  /** Speed multiplier while Shift is held. */
  sprintMultiplier?: number;
  /** Radians of rotation per pixel of left-drag. */
  lookSpeed?: number;
  /** Meters of movement per pixel of right-drag. */
  panSpeed?: number;
  /** Meters of movement per pixel of wheel scroll. */
  wheelSpeed?: number;
  /** Meters of movement per pixel two fingers move apart. */
  pinchSpeed?: number;
};

/** Vertical field of view, and the horizontal one an upright phone keeps at least. */
const FOV = 50;
const MIN_HORIZONTAL_FOV = 42;

const UP = new Vector3(0, 1, 0);
const MAX_PITCH = Math.PI / 2 - 0.01;
/** Where focusOn() puts the camera: meters back from and above the target. */
const FOCUS_DISTANCE = 1.8;
const FOCUS_HEIGHT = 1.1;

/** Whether a text field has focus (keyboard shortcuts should be ignored). */
export function isEditableFocused() {
  const el = document.activeElement;
  return (
    el instanceof HTMLInputElement ||
    el instanceof HTMLTextAreaElement ||
    el instanceof HTMLSelectElement ||
    (el instanceof HTMLElement && el.isContentEditable)
  );
}

/**
 * First-person camera for walking through a scanned room.
 *
 * Mouse: left-drag looks around in place, right-drag pans (moves the camera
 * in the screen plane), wheel moves along the view direction.
 * Touch: one finger turns the view (the room follows the finger), two fingers
 * pan, pinching moves along the view direction.
 * Keyboard: WASD / arrows move on the horizontal plane, E/Space and Q move
 * up/down, Shift sprints.
 */
export default function FlyControls({
  initialTarget = [0, 1, 0],
  speed = 3,
  sprintMultiplier = 3,
  lookSpeed = 0.004,
  panSpeed = 0.01,
  wheelSpeed = 0.01,
  pinchSpeed = 0.006,
}: Props) {
  const [, getKeys] = useKeyboardControls<MoveAction>();
  // Read camera / canvas through get() inside effects and frames, so they are
  // never mutated as render-time values (react-hooks/immutability).
  const getState = useThree((s) => s.get);

  const angles = useRef({ yaw: 0, pitch: 0 });
  const forward = useRef(new Vector3()).current;
  const right = useRef(new Vector3()).current;
  const move = useRef(new Vector3()).current;

  const [tx, ty, tz] = initialTarget;

  const homeView = useViewerStore((s) => s.homeView);

  // Aim at the initial target, then jump to the scan's computed home view once
  // it is available. Yaw/pitch are re-seeded from the resulting orientation.
  useEffect(() => {
    const { camera } = getState();
    if (homeView) {
      camera.position.set(...homeView.position);
      camera.lookAt(...homeView.target);
    } else {
      camera.lookAt(tx, ty, tz);
    }
    const e = new Euler().setFromQuaternion(camera.quaternion, "YXZ");
    angles.current = { yaw: e.y, pitch: e.x };
    camera.rotation.order = "YXZ";
  }, [getState, homeView, tx, ty, tz]);

  // Focus requests: step back from the target toward the room center (the
  // scan is centered at x = z = 0) and look down at it, so the camera stays
  // inside the room. Near the center, step back along the current heading.
  const focusRequest = useViewerStore((s) => s.focusRequest);
  useEffect(() => {
    if (!focusRequest) return;
    const { camera } = getState();
    const target = new Vector3(...focusRequest.target);
    const back = new Vector3(-target.x, 0, -target.z);
    if (back.length() < 0.5) {
      camera.getWorldDirection(back);
      back.set(-back.x, 0, -back.z);
    }
    if (back.lengthSq() < 1e-6) back.set(0, 0, 1);
    back.normalize().multiplyScalar(FOCUS_DISTANCE);
    camera.position.copy(target).add(back).add(new Vector3(0, FOCUS_HEIGHT, 0));
    camera.lookAt(target);
    const e = new Euler().setFromQuaternion(camera.quaternion, "YXZ");
    angles.current = { yaw: e.y, pitch: e.x };
  }, [focusRequest, getState]);

  // An upright phone would only show a narrow strip of the room: widen the view.
  const aspect = useThree((s) => s.size.width / Math.max(1, s.size.height));
  useEffect(() => {
    const { camera } = getState();
    if (!(camera instanceof PerspectiveCamera)) return;
    const needed = (2 * Math.atan(Math.tan((MIN_HORIZONTAL_FOV * Math.PI) / 360) / aspect) * 180) / Math.PI;
    camera.fov = Math.min(75, Math.max(FOV, needed));
    camera.updateProjectionMatrix();
  }, [aspect, getState]);

  // Mouse: left = look, right = pan, wheel = forward/back.
  useEffect(() => {
    const { camera, gl } = getState();
    const dom = gl.domElement;
    let button: number | null = null;
    const tmp = new Vector3();

    const applyRotation = () => {
      const a = angles.current;
      camera.rotation.set(a.pitch, a.yaw, 0, "YXZ");
    };

    const look = (dx: number, dy: number) => {
      const a = angles.current;
      a.yaw -= dx * lookSpeed;
      a.pitch = Math.max(-MAX_PITCH, Math.min(MAX_PITCH, a.pitch - dy * lookSpeed));
      applyRotation();
    };
    // Content follows the cursor or fingers.
    const pan = (dx: number, dy: number) => {
      tmp.set(1, 0, 0).applyQuaternion(camera.quaternion);
      camera.position.addScaledVector(tmp, -dx * panSpeed);
      tmp.set(0, 1, 0).applyQuaternion(camera.quaternion);
      camera.position.addScaledVector(tmp, dy * panSpeed);
    };

    /** Fingers on the canvas, by pointer id. */
    const touches = new Map<number, { x: number; y: number }>();
    /** Middle of the first two fingers and their distance. */
    const pair = () => {
      const [a, b] = [...touches.values()];
      return { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2, spread: Math.hypot(a.x - b.x, a.y - b.y) };
    };
    const onTouchMove = (e: PointerEvent) => {
      const last = touches.get(e.pointerId);
      if (!last) return;
      const now = { x: e.clientX, y: e.clientY };
      if (touches.size === 1) {
        touches.set(e.pointerId, now);
        if (!getObjectDrag()) look(last.x - now.x, last.y - now.y);
        return;
      }
      const before = pair();
      touches.set(e.pointerId, now);
      const after = pair();
      pan(after.x - before.x, after.y - before.y);
      camera.getWorldDirection(tmp);
      camera.position.addScaledVector(tmp, (after.spread - before.spread) * pinchSpeed);
    };

    const onPointerDown = (e: PointerEvent) => {
      if (e.pointerType === "touch") {
        touches.set(e.pointerId, { x: e.clientX, y: e.clientY });
        if (touches.size > 1) endObjectDrag();
        return;
      }
      if (e.button !== 0 && e.button !== 2) return;
      button = e.button;
      dom.setPointerCapture(e.pointerId);
    };
    const onPointerUp = (e: PointerEvent) => {
      if (touches.delete(e.pointerId)) return;
      if (e.button !== button) return;
      button = null;
      if (dom.hasPointerCapture(e.pointerId)) dom.releasePointerCapture(e.pointerId);
    };
    const onPointerMove = (e: PointerEvent) => {
      if (e.pointerType === "touch") return onTouchMove(e);
      if (button === null) return;
      const dx = e.movementX;
      const dy = e.movementY;
      if (button === 0) {
        // Left-drag on a placed object moves the object instead.
        if (getObjectDrag()) return;
        // FPS-style: drag right looks right, drag down looks down.
        // Use a negative lookSpeed for "grab the world" (Street View) style.
        look(dx, dy);
      } else {
        pan(dx, dy);
      }
    };
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const px = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaY; // lines -> px
      const step = Math.max(-2, Math.min(2, -px * wheelSpeed)); // cap per event
      camera.getWorldDirection(tmp);
      camera.position.addScaledVector(tmp, step);
    };
    const onContextMenu = (e: MouseEvent) => e.preventDefault();

    dom.style.touchAction = "none";
    dom.addEventListener("pointerdown", onPointerDown);
    dom.addEventListener("pointerup", onPointerUp);
    dom.addEventListener("pointercancel", onPointerUp);
    dom.addEventListener("pointermove", onPointerMove);
    dom.addEventListener("wheel", onWheel, { passive: false });
    dom.addEventListener("contextmenu", onContextMenu);
    return () => {
      dom.removeEventListener("pointerdown", onPointerDown);
      dom.removeEventListener("pointerup", onPointerUp);
      dom.removeEventListener("pointercancel", onPointerUp);
      dom.removeEventListener("pointermove", onPointerMove);
      dom.removeEventListener("wheel", onWheel);
      dom.removeEventListener("contextmenu", onContextMenu);
    };
  }, [getState, lookSpeed, panSpeed, wheelSpeed, pinchSpeed]);

  // Keyboard movement.
  useFrame(({ camera }, delta) => {
    // Keys are captured on window; don't fly while the user types in the UI.
    if (isEditableFocused()) return;
    const k = getKeys();
    const f = Number(k.forward) - Number(k.backward);
    const r = Number(k.right) - Number(k.left);
    const u = Number(k.up) - Number(k.down);
    if (!f && !r && !u) return;

    const yaw = angles.current.yaw;
    forward.set(-Math.sin(yaw), 0, -Math.cos(yaw)); // horizontal heading
    right.crossVectors(forward, UP).normalize();

    move
      .set(0, 0, 0)
      .addScaledVector(forward, f)
      .addScaledVector(right, r)
      .addScaledVector(UP, u);
    if (move.lengthSq() === 0) return;

    // Clamp delta so a tab switch doesn't teleport the camera.
    const dt = Math.min(delta, 0.1);
    move.normalize().multiplyScalar(speed * (k.sprint ? sprintMultiplier : 1) * dt);
    camera.position.add(move);
  });

  return null;
}
