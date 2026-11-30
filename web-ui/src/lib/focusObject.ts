import { getCatalogItem } from "@/lib/objectCatalog";
import { useObjectStore } from "@/store/objects";
import { useViewerStore } from "@/store/viewer";

/** Points the camera at a placed object (its middle, using the catalog height). */
export function focusObject(id: string) {
  const obj = useObjectStore.getState().objects.find((o) => o.id === id);
  if (!obj) return;
  const height = ((getCatalogItem(obj.catalogId)?.dims?.[2] ?? 80) / 100) * obj.scale[1];
  const [x, y, z] = obj.position;
  useViewerStore.getState().focusOn([x, y + height / 2, z]);
}
