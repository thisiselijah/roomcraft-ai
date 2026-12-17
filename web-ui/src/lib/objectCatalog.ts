import { getGeneratedCatalogItem, toCatalogItem, useGeneratedFurniture } from "@/store/generatedFurniture";

/**
 * Furniture point clouds in /object (served at /objects via a symlink), plus
 * items generated from photos by the Module B service (store/generatedFurniture).
 *
 * All files are Y-up. Two kinds of local frames exist (see the PLY header
 * comments):
 *  - metric:     units are meters and the base sits at y = 0
 *                (`module_b_metric_local`, plus 02 which has no comment but
 *                measures like meters). These can be placed directly.
 *  - normalized: centered at the origin and scaled to fit ~1 unit
 *                (`module_b_object_local`, `units normalized`). Their real size
 *                is unknown, so they can't be placed until scale is calibrated.
 *  - canonical:  a normalized file that Module C has calibrated. Its
 *                `sourceToCanonical` matrix (from module_c/examples/room/
 *                geometry.json; the PLYs are byte-identical to Module C's)
 *                scales, uprights and turns it into Module C's metric Z-up
 *                frame, so it can be placed, by hand or by AI instructions.
 *
 * object/placement_assets.json lists the same furniture for Module C (except
 * its own three): the matrices and sizes here must match it. Sizes of 05, 08
 * and 09 are typical ones for that furniture, not measured.
 */

export const OBJECT_CATEGORIES = ["Seating", "Tables", "Beds", "Storage", "Decor"] as const;
export type ObjectCategory = (typeof OBJECT_CATEGORIES)[number];

export type CatalogItem = {
  id: string;
  name: string;
  category: ObjectCategory;
  url: string;
  /** The photo the point cloud was generated from. */
  thumbnail: string;
  /** Whether the PLY is in meters (placeable). */
  metric: boolean;
  /** W × D × H in cm (x, z, y extents of the PLY), for metric items. */
  dims: [number, number, number] | null;
  /**
   * Row-major 4×4 matrix from the PLY to Module C's canonical frame (meters,
   * Z-up, bounding box centered). The viewer then turns Z-up into Y-up.
   */
  sourceToCanonical?: number[];
  /** Module C asset name, when AI placement can use this item. */
  placementAsset?: string;
  /** What to call it in a placement instruction. */
  aiName?: string;
  /** Names of the PLY's parts by object_id (Module B manifests). */
  partNames?: Record<number, string>;
  /** Where Module B's export can read the PLY: a bundled object folder or a generated item. */
  source: { kind: "bundled"; dir: string } | { kind: "generated"; id: string };
};

function item(
  dir: string,
  name: string,
  category: ObjectCategory,
  thumbnail: "input.webp" | "input.jpg",
  dims: [number, number, number] | null,
): CatalogItem {
  return {
    id: dir,
    name,
    category,
    url: `/objects/${dir}/pointcloud.ply`,
    thumbnail: `/objects/${dir}/${thumbnail}`,
    metric: dims !== null,
    dims,
    source: { kind: "bundled", dir },
  };
}

/** Marks an item as calibrated by Module C (dims are the canonical x, y, z size). */
function canonical(
  it: CatalogItem,
  placementAsset: string,
  aiName: string,
  sourceToCanonical: number[],
): CatalogItem {
  return { ...placeable(it, placementAsset, aiName), sourceToCanonical };
}

/** Marks an item AI instructions can place. */
function placeable(it: CatalogItem, placementAsset: string, aiName: string): CatalogItem {
  return { ...it, placementAsset, aiName };
}

export const OBJECT_CATALOG: CatalogItem[] = [
  placeable(item("02_table_and_4_chairs", "Table & 4 Chairs", "Tables", "input.webp", [259, 223, 80]), "table_set", "一桌四椅"),
  placeable(item("06_white_bed_hard_surface", "White Bed", "Beds", "input.webp", [201, 207, 68]), "white_bed", "白色床"),
  placeable(item("07_white_wardrobe_hard_surface", "White Wardrobe", "Storage", "input.webp", [118, 55, 176]), "white_wardrobe", "白色衣櫃"),
  canonical(item("01_single_chair", "Single Chair", "Seating", "input.webp", [51, 52, 85]), "single_chair", "單椅", [
    0.42789827006516157, -0.28415719014000335, -0.9216382328247759, -0.025105734440828486,
    -0.9643685576073832, -0.1130198866277318, -0.4128911003670406, -0.030139574069816762,
    0.012475015466640989, 1.0098219976588887, -0.3055538863616603, -0.060870650170842026,
    0, 0, 0, 1,
  ]),
  canonical(item("03_dog", "Dog", "Decor", "input.webp", [42, 73, 40]), "dog", "狗", [
    0, 0, -0.7400301646517798, -0.034780881723208874,
    -0.7400301646517798, 0, 0, 0.00353316075778894,
    0, 0.7400301646517798, 0, -0.020628218612977936,
    0, 0, 0, 1,
  ]),
  canonical(item("04_shark", "Shark", "Decor", "input.webp", [50, 26, 36]), "shark", "鯊魚", [
    0.5405151603416919, 0, 0, 0.015701147902561097,
    0, 1.2001847523406093e-16, -0.5405151603416919, -0.01561664214990366,
    0, 0.5405151603416919, 1.2001847523406093e-16, -0.006076416267927616,
    0, 0, 0, 1,
  ]),
  canonical(item("09_office_chair", "Office Chair", "Seating", "input.jpg", [66, 60, 110]), "office_chair", "辦公椅", [
    1.171585471, 0.031374468, 0.369229565, 0.022437604,
    0.370942177, -0.099400774, -1.168573319, -0.018482894,
    3.133e-05, 1.230743882, -0.10467916, -0.056932616,
    0, 0, 0, 1,
  ]),
  canonical(item("05_wood_bed", "Wood Bed", "Beds", "input.webp", [168, 209, 92]), "wood_bed", "木床", [
    1.791183627, 0.315961822, 1.454726903, 0.045639253,
    1.752135471, -0.631272517, -2.020268098, -0.025086817,
    0.108066225, 2.380357819, -0.650066101, -0.11203589,
    0, 0, 0, 1,
  ]),
  canonical(item("08_wood_wardrobe", "Wood Wardrobe", "Storage", "input.jpg", [98, 57, 200]), "wood_wardrobe", "木衣櫃", [
    1.862716011, 0.076496724, 0.719986972, 0.006397782,
    0.792461095, -0.232904871, -2.025472081, 0.006943684,
    0.006469822, 2.204629166, -0.250974473, -0.020285174,
    0, 0, 0, 1,
  ]),
];

const BY_ID = new Map(OBJECT_CATALOG.map((it) => [it.id, it]));

/** A bundled or generated catalog item (non-reactive). */
export function getCatalogItem(id: string): CatalogItem | undefined {
  return BY_ID.get(id) ?? getGeneratedCatalogItem(id);
}

/** Catalog item for a Module C asset name (e.g. "shark"), bundled or generated. */
export function catalogItemForAsset(asset: string): CatalogItem | undefined {
  return OBJECT_CATALOG.find((it) => it.placementAsset === asset) ?? generatedItems().find((it) => it.placementAsset === asset);
}

/** Generated items that can be placed, newest first. */
export function generatedItems(): CatalogItem[] {
  return useGeneratedFurniture.getState().items.flatMap((it) => toCatalogItem(it) ?? []);
}

/** Like getCatalogItem, but re-renders when generated items change. */
export function useCatalogItem(id: string): CatalogItem | undefined {
  useGeneratedFurniture((s) => s.items);
  return getCatalogItem(id);
}
