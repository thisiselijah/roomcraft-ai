/** The scan's horizontal footprint (scan coordinates, Z-up, meters). */
export type Footprint = {
  /** Center (x, y) and size (x, y extents). */
  center: [number, number];
  size: [number, number];
};

const SAMPLE = 200_000;

/** 1st–99th percentile of x and y, so stray points don't stretch it. */
export function roomFootprint(positions: ArrayLike<number>): Footprint {
  const n = Math.floor(positions.length / 3);
  const step = Math.max(1, Math.floor(n / SAMPLE));
  const xs: number[] = [];
  const ys: number[] = [];
  for (let i = 0; i < n; i += step) {
    xs.push(positions[3 * i]);
    ys.push(positions[3 * i + 1]);
  }
  const pct = (values: number[], q: number) => {
    const sorted = Float64Array.from(values).sort();
    return sorted.length ? sorted[Math.min(sorted.length - 1, Math.floor(q * sorted.length))] : 0;
  };
  const [x0, x1, y0, y1] = [pct(xs, 0.01), pct(xs, 0.99), pct(ys, 0.01), pct(ys, 0.99)];
  return { center: [(x0 + x1) / 2, (y0 + y1) / 2], size: [x1 - x0, y1 - y0] };
}
