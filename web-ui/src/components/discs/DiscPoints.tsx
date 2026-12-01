"use client";

import { useEffect, useMemo } from "react";
import { useFrame } from "@react-three/fiber";
import type { BufferGeometry, Plane } from "three";
import { DiscPointsMaterial } from "./DiscPointsMaterial";

type Props = {
  geometry: BufferGeometry;
  position: [number, number, number];
  rotation: [number, number, number];
  /** Per-point coverage radius (m) and normals from the point analysis. */
  radius: Float32Array;
  normals: Float32Array;
  sizeScale?: number;
  /** World-space clipping planes (whole discs, by their centers). */
  clippingPlanes?: Plane[];
};

/** Gap-free crisp points: Voronoi-sized discs with paraboloid depth. */
export default function DiscPoints({
  geometry,
  position,
  rotation,
  radius,
  normals,
  sizeScale = 1,
  clippingPlanes,
}: Props) {
  const discs = useMemo(() => new DiscPointsMaterial(geometry, radius, normals), [geometry, radius, normals]);
  useEffect(() => () => discs.dispose(), [discs]);
  useEffect(() => discs.setSizeScale(sizeScale), [discs, sizeScale]);
  useEffect(() => discs.setClippingPlanes(clippingPlanes ?? null), [discs, clippingPlanes]);
  useFrame(({ gl, camera }) => discs.update(gl, camera));

  return (
    <group position={position}>
      <points geometry={discs.geometry} material={discs.material} rotation={rotation} />
    </group>
  );
}
