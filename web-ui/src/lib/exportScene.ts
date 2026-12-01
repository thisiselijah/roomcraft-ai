import { getCatalogItem } from "@/lib/objectCatalog";
import { partToRoom, usePartsInfo } from "@/lib/objectParts";
import { getScene } from "@/lib/sceneCatalog";
import { errorText, type ExportResult } from "@/store/generatedFurniture";
import { useObjectStore } from "@/store/objects";
import { useViewerStore } from "@/store/viewer";

/**
 * Merge the room scan with every visible placed object (each part with its
 * own 4x4 matrix into the room's coordinates) through Module B's
 * merge_with_module_a.py. The room keeps object_id 0; each exported part gets
 * its own id from 1.
 */
export async function exportScene(): Promise<ExportResult> {
  const { sceneId, sceneOffset } = useViewerStore.getState();
  const scene = getScene(sceneId);
  if (!scene) throw new Error("Choose a scan first.");
  if (!sceneOffset) throw new Error("The room is still loading.");
  const infos = usePartsInfo.getState().byCatalogId;
  const objects = [];
  for (const o of useObjectStore.getState().objects) {
    if (!o.visible) continue;
    const item = getCatalogItem(o.catalogId);
    const info = item && infos[item.id];
    if (!item || !info) throw new Error(`${item?.name ?? o.catalogId} hasn't loaded yet.`);
    const split = info.parts.length > 1;
    for (const part of info.parts) {
      if (o.parts[part.objectId]?.visible === false) continue;
      objects.push({
        source: item.source.kind,
        item: item.source.kind === "generated" ? item.source.id : item.source.dir,
        object_id: split ? part.objectId : null,
        matrix: partToRoom(o, item, info, part, sceneOffset),
        label: split ? `${item.name} ${item.partNames?.[part.objectId] ?? `part ${part.objectId}`}` : item.name,
      });
    }
  }
  if (!objects.length) throw new Error("Place some furniture first.");
  const res = await fetch("/api/module-b/exports", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ scene: scene.id, objects }),
  });
  if (!res.ok) throw new Error(await errorText(res));
  return (await res.json()) as ExportResult;
}
