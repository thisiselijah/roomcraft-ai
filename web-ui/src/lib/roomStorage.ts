import type { SceneQuality, SceneScale } from "@/lib/sceneCatalog";

/**
 * Rooms kept in this browser (IndexedDB): the user's own scans never stay on
 * the server. Each record holds the PLY and what the UI shows about it.
 */

export type StoredRoom = {
  id: string;
  name: string;
  createdAt: number;
  points: number;
  sizeMB: number;
  hasInferred: boolean;
  quality: SceneQuality | null;
  scale: SceneScale | null;
  ply: Blob;
  /** SpatialLM's layout.txt, once Module C has recognized the room, so it needn't again. */
  layout?: string;
};

const DB = "roomcraft";
const STORE = "rooms";

function open(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB, 1);
    req.onupgradeneeded = () => req.result.createObjectStore(STORE, { keyPath: "id" });
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

async function run<T>(mode: IDBTransactionMode, op: (store: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  const db = await open();
  try {
    return await new Promise<T>((resolve, reject) => {
      const tx = db.transaction(STORE, mode);
      const req = op(tx.objectStore(STORE));
      tx.oncomplete = () => resolve(req.result);
      tx.onerror = tx.onabort = () => reject(tx.error ?? new Error("browser storage failed"));
    });
  } finally {
    db.close();
  }
}

export const roomStorage = {
  all: () => run("readonly", (s) => s.getAll() as IDBRequest<StoredRoom[]>),
  put: (room: StoredRoom) => run("readwrite", (s) => s.put(room)).then(() => undefined),
  remove: (id: string) => run("readwrite", (s) => s.delete(id)).then(() => undefined),
};
