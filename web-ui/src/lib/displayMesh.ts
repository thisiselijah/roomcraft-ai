import { useEffect, useState } from "react";
import {
  BufferAttribute,
  DoubleSide,
  MeshBasicMaterial,
  MeshStandardMaterial,
  Uint16BufferAttribute,
  type BufferGeometry,
  type Material,
  type Mesh,
  type Object3D,
  type Plane,
} from "three";
import { SRGB8_TO_LINEAR16 } from "./displayGeometry";

/**
 * Display meshes: GLBs in exactly their point cloud's frame, drawn instead of
 * the points in "mesh" mode (scripts/build_meshes.py for bundled scans and
 * furniture, Module B for generated items). Nodes: "measured" / "inferred"
 * for rooms, "object_<id>" per part for furniture.
 *
 * Their COLOR_0 holds sRGB bytes like the PLYs (trimesh writes them as is);
 * they are decoded to 16-bit linear here, as for the points. Textured meshes
 * (SF3D) keep their own materials.
 *
 * scripts/bake_lighting.py adds Blender-baked per-vertex attributes:
 *  - "_LIGHT": diffuse lighting (direct + bounced), mean luminance 1. Such
 *    meshes are drawn unlit as color × light, so they look rendered from any
 *    angle and are, on average, as bright as the points.
 *  - "_AO": ambient occlusion, used (dimming the ambient light only, like
 *    three.js' aoMap) by meshes that have no baked lighting.
 * setBakedLighting() turns both on and off.
 */

/** Largest brightening of open surfaces when keeping the average with AO on. */
const AO_MAX_GAIN = 1.15;
const bakedStrength = { value: 1 };

/** Turns baked lighting / AO on or off for every display mesh. */
export function setBakedLighting(on: boolean) {
  bakedStrength.value = on ? 1 : 0;
}

/** Multiplies the indirect (ambient) light by the "bakedAO" vertex attribute. */
function withVertexAO<M extends Material>(material: M): M {
  material.onBeforeCompile = (shader) => {
    shader.uniforms.bakedStrength = bakedStrength;
    shader.vertexShader = shader.vertexShader
      .replace("#include <common>", "#include <common>\nattribute float bakedAO;\nvarying float vBakedAO;")
      .replace("#include <begin_vertex>", "#include <begin_vertex>\nvBakedAO = bakedAO;");
    shader.fragmentShader = shader.fragmentShader
      .replace("#include <common>", "#include <common>\nvarying float vBakedAO;\nuniform float bakedStrength;")
      .replace(
        "#include <aomap_fragment>",
        "#include <aomap_fragment>\nreflectedLight.indirectDiffuse *= mix(1.0, vBakedAO, bakedStrength);",
      );
  };
  material.customProgramCacheKey = () => "baked-ao";
  return material;
}

/** Multiplies the (unlit) color by the "bakedLight" vertex attribute. */
function withBakedLight<M extends Material>(material: M): M {
  material.onBeforeCompile = (shader) => {
    shader.uniforms.bakedStrength = bakedStrength;
    shader.vertexShader = shader.vertexShader
      .replace("#include <common>", "#include <common>\nattribute vec3 bakedLight;\nvarying vec3 vBakedLight;")
      .replace("#include <begin_vertex>", "#include <begin_vertex>\nvBakedLight = bakedLight;");
    shader.fragmentShader = shader.fragmentShader
      .replace("#include <common>", "#include <common>\nvarying vec3 vBakedLight;\nuniform float bakedStrength;")
      .replace(
        "#include <color_fragment>",
        "#include <color_fragment>\ndiffuseColor.rgb *= mix(vec3(1.0), vBakedLight, bakedStrength);",
      );
  };
  material.customProgramCacheKey = () => "baked-light";
  return material;
}

type Shading = "plain" | "ao" | "light";

/** Double-sided (reconstructed faces aren't consistently wound); scanned colors are final: no tone mapping. */
const COMMON = { vertexColors: true, side: DoubleSide, toneMapped: false } as const;
const materials = new Map<string, Material>();

/** Shared vertex-color material per shading, optionally clipped (the room's cutaway). */
function vertexColorMaterial(shading: Shading, clip: Plane[] | null): Material {
  const key = `${shading}|${clip ? "clip" : ""}`;
  let material = materials.get(key);
  if (!material) {
    material =
      shading === "light"
        ? withBakedLight(new MeshBasicMaterial(COMMON))
        : new MeshStandardMaterial({ ...COMMON, roughness: 0.85, metalness: 0 });
    if (shading === "ao") withVertexAO(material);
    if (clip) material.clippingPlanes = clip;
    materials.set(key, material);
  }
  return material;
}

/**
 * The GLBs' "_ao" becomes "bakedAO", scaled so the mean is about 1 (capped at
 * AO_MAX_GAIN); "_light" becomes "bakedLight" as is.
 */
function prepareBaked(root: Object3D) {
  const withAO: BufferGeometry[] = [];
  root.traverse((object) => {
    const g = (object as Mesh).isMesh ? (object as Mesh).geometry : null;
    if (!g) return;
    if (g.hasAttribute("_light")) {
      g.setAttribute("bakedLight", g.getAttribute("_light"));
      g.deleteAttribute("_light");
    }
    if (g.hasAttribute("_ao")) withAO.push(g);
  });
  let sum = 0;
  let count = 0;
  for (const g of withAO) {
    const a = g.getAttribute("_ao").array;
    for (let i = 0; i < a.length; i++) sum += a[i];
    count += a.length;
  }
  const gain = Math.min(AO_MAX_GAIN, count && sum ? count / sum : 1);
  for (const g of withAO) {
    const src = g.getAttribute("_ao").array;
    const out = new Float32Array(src.length);
    for (let i = 0; i < src.length; i++) out[i] = src[i] * gain;
    g.setAttribute("bakedAO", new BufferAttribute(out, 1));
    g.deleteAttribute("_ao");
  }
}

/**
 * Decodes colors and assigns materials in place, once per loaded GLB. `clip`:
 * clipping planes for every mesh in it (the room's cutaway).
 */
export function prepareDisplayScene<T extends Object3D>(root: T, clip: Plane[] | null = null): T {
  if (root.userData.displayReady) return root;
  prepareBaked(root);
  root.traverse((object) => {
    const mesh = object as Mesh;
    if (!mesh.isMesh) return;
    const g = mesh.geometry;
    const shading: Shading = g.hasAttribute("bakedLight") ? "light" : g.hasAttribute("bakedAO") ? "ao" : "plain";
    const own = (Array.isArray(mesh.material) ? mesh.material : [mesh.material]) as Material[];
    const map = own.map((m) => ("map" in m ? (m.map as MeshStandardMaterial["map"]) : null)).find(Boolean);
    const color = g.getAttribute("color");
    if (!map && color && color.array instanceof Uint8Array) {
      const raw = color.array;
      const out = new Uint16Array(raw.length);
      const size = color.itemSize;
      for (let i = 0; i < raw.length; i++) {
        // Alpha (4th component) is linear already.
        out[i] = i % size === 3 ? raw[i] * 257 : SRGB8_TO_LINEAR16[raw[i]];
      }
      g.setAttribute("color", new Uint16BufferAttribute(out, size, true));
      mesh.material = vertexColorMaterial(shading, clip);
      return;
    }
    if (map && shading === "light") {
      // Textured and baked: unlit texture × baked light.
      const material = withBakedLight(new MeshBasicMaterial({ map, side: DoubleSide, toneMapped: false }));
      if (clip) material.clippingPlanes = clip;
      mesh.material = material;
      return;
    }
    for (const m of own) {
      m.side = DoubleSide;
      m.toneMapped = false;
      if (shading === "ao") withVertexAO(m);
      if (clip) m.clippingPlanes = clip;
    }
  });
  root.userData.displayReady = true;
  return root;
}

const available = new Map<string, Promise<boolean>>();

function checkMesh(url: string): Promise<boolean> {
  let check = available.get(url);
  if (!check) {
    check = fetch(url, { method: "HEAD" })
      .then((r) => r.ok && !(r.headers.get("content-type") ?? "").includes("text/html"))
      .catch(() => false);
    available.set(url, check);
  }
  return check;
}

/**
 * Whether a display mesh exists: true / false, or null while checking.
 * Bundled meshes are optional files; service meshes (/api/…) are only
 * listed when they exist.
 */
export function useMeshAvailable(url: string | null | undefined): boolean | null {
  const [result, setResult] = useState<{ url: string; ok: boolean } | null>(null);
  const known = !url ? false : url.startsWith("/api/") ? true : null;
  useEffect(() => {
    if (!url || known !== null) return;
    let live = true;
    checkMesh(url).then((ok) => live && setResult({ url, ok }));
    return () => {
      live = false;
    };
  }, [url, known]);
  if (known !== null) return known;
  return result && result.url === url ? result.ok : null;
}
