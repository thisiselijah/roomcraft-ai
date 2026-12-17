import { PLYLoader } from "three/addons/loaders/PLYLoader.js";

/** Vertex count and whether there is an `inferred` field, from a PLY's header. */
export async function plyHeader(file: Blob): Promise<{ points: number; hasInferred: boolean }> {
  const head = new TextDecoder("latin1").decode(await file.slice(0, 4096).arrayBuffer());
  const end = head.indexOf("end_header");
  if (!head.startsWith("ply") || end < 0) throw new Error("Not a PLY file.");
  const header = head.slice(0, end);
  const points = Number(/element vertex (\d+)/.exec(header)?.[1] ?? NaN);
  if (!Number.isFinite(points) || points === 0) throw new Error("The PLY file has no points.");
  return { points, hasInferred: /property \w+ inferred\b/.test(header) };
}

/**
 * The room reduced to what Module C needs: one point per voxel (mean position
 * and color) at SpatialLM's grid size (32 m / 1280 bins = 2.5 cm; it
 * downsamples to that itself), as a binary PLY with x y z, plus red green blue
 * if `colors`. SpatialLM needs the colors (without them it takes chairs for
 * plants); placing objects in a room whose layout is known only needs positions.
 * Finer detail and the `inferred` flags stay on this computer.
 */
export async function reduceForPlacement(file: Blob, colors: boolean, voxel = 0.025): Promise<Blob> {
  // The raw sRGB bytes (PLYLoader's "color" is converted to linear).
  const loader = new PLYLoader();
  loader.setCustomPropertyNameMapping({ srgb: ["red", "green", "blue"] });
  const geometry = loader.parse(await file.arrayBuffer());
  const pos = geometry.getAttribute("position");
  const col = geometry.getAttribute("srgb");
  if (!col && colors) throw new Error("The room has no colors, which layout recognition needs.");
  const cells = new Map<string, number[]>(); // key -> [sx, sy, sz, sr, sg, sb, n]
  for (let i = 0; i < pos.count; i++) {
    const x = pos.getX(i), y = pos.getY(i), z = pos.getZ(i);
    const key = `${Math.floor(x / voxel)},${Math.floor(y / voxel)},${Math.floor(z / voxel)}`;
    const c = cells.get(key);
    if (c) {
      c[0] += x; c[1] += y; c[2] += z;
      if (col) {
        c[3] += col.getX(i); c[4] += col.getY(i); c[5] += col.getZ(i);
      }
      c[6]++;
    } else {
      cells.set(key, [x, y, z, col?.getX(i) ?? 0, col?.getY(i) ?? 0, col?.getZ(i) ?? 0, 1]);
    }
  }
  geometry.dispose();

  const header = new TextEncoder().encode(
    "ply\nformat binary_little_endian 1.0\n" +
      `element vertex ${cells.size}\n` +
      "property float x\nproperty float y\nproperty float z\n" +
      (colors ? "property uchar red\nproperty uchar green\nproperty uchar blue\n" : "") +
      "end_header\n",
  );
  const stride = colors ? 15 : 12;
  const body = new DataView(new ArrayBuffer(cells.size * stride));
  let o = 0;
  for (const [sx, sy, sz, sr, sg, sb, n] of cells.values()) {
    body.setFloat32(o, sx / n, true);
    body.setFloat32(o + 4, sy / n, true);
    body.setFloat32(o + 8, sz / n, true);
    if (colors) {
      body.setUint8(o + 12, Math.round(sr / n));
      body.setUint8(o + 13, Math.round(sg / n));
      body.setUint8(o + 14, Math.round(sb / n));
    }
    o += stride;
  }
  return new Blob([header, body.buffer], { type: "application/octet-stream" });
}
