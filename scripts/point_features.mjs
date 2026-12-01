// Disc coverage radius per point, from the web-ui's own code (lib/pointFeatures.ts),
// so meshes are trimmed exactly where the Disc mode's discs reach.
//
//   node scripts/point_features.mjs positions.f32 radius.f32
//
// positions.f32: little-endian float32 xyz; radius.f32: float32 per point (meters).
// Node >= 23.6 runs the TypeScript directly (type stripping).
import { readFileSync, writeFileSync } from "node:fs";
import { registerHooks } from "node:module";

// The web-ui imports siblings without an extension (bundler style).
registerHooks({
  resolve(specifier, context, nextResolve) {
    try {
      return nextResolve(specifier, context);
    } catch (error) {
      if (specifier.startsWith(".")) return nextResolve(`${specifier}.ts`, context);
      throw error;
    }
  },
});

const { computePointFeatures } = await import("../web-ui/src/lib/pointFeatures.ts");
const [input, output] = process.argv.slice(2);
const bytes = readFileSync(input);
const positions = new Float32Array(bytes.buffer, bytes.byteOffset, bytes.byteLength / 4);
const start = performance.now();
const features = computePointFeatures(positions);
writeFileSync(output, Buffer.from(features.radius.buffer));
console.log(
  `point_features: ${features.radius.length} points, median radius ${(features.medianRadius * 100).toFixed(2)} cm, ` +
    `${Math.round(performance.now() - start)} ms`,
);
