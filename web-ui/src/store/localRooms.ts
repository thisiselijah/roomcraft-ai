import { create } from "zustand";
import { plyHeader } from "@/lib/ply";
import { roomStorage, type StoredRoom } from "@/lib/roomStorage";
import type { SceneInfo, SceneQuality, SceneScale } from "@/lib/sceneCatalog";
import { errorText } from "@/store/generatedFurniture";

/**
 * The user's own rooms, kept on this computer (lib/roomStorage.ts).
 *
 * A phone video goes to the Module A service through /api/module-a; the
 * service builds the room, the browser downloads it, stores it here and tells
 * the service to delete it. A room saved earlier as a .ply can be opened again.
 */

const API = "/api/module-a";
const POLL_MS = 2000;
/** Jobs still on the server, so a reload keeps waiting for them. */
const JOBS_KEY = "roomcraft.module-a-jobs";

/** A video being turned into a room by Module A (mirrors the service's JobRecord). */
export type RoomJob = {
  id: string;
  /** Shown here only; the service never gets the file name. */
  name: string;
  status: "queued" | "running" | "succeeded" | "failed";
  stage: string;
  /** 0-1. */
  progress: number;
  error: string | null;
};

type ServiceJob = Omit<RoomJob, "name"> & {
  points: number | null;
  size_mb: number | null;
  has_inferred: boolean;
  quality: SceneQuality | null;
  scale: SceneScale | null;
};

/** A video on its way to the service. */
export type Upload = { name: string; sent: number; total: number };

type State = {
  rooms: StoredRoom[];
  jobs: RoomJob[];
  upload: Upload | null;
  /** Module A reachable; "offline" disables video uploads. */
  service: "unknown" | "online" | "offline";
  /** Reads the stored rooms and resumes waiting for unfinished jobs. */
  load: () => Promise<void>;
  /** `phoneHeight` in meters sets the scale when no A4 sheet was filmed. */
  createFromVideo: (video: File, phoneHeight?: number) => Promise<void>;
  /** Adds a room saved earlier (a .ply in meters, Z up). */
  openPly: (file: File) => Promise<StoredRoom>;
  /** Keeps the layout Module C recognized with the room. */
  setLayout: (id: string, layout: string) => Promise<void>;
  remove: (id: string) => Promise<void>;
  /** Removes a failed job from the list. */
  dismissJob: (id: string) => void;
};

let pollTimer: ReturnType<typeof setTimeout> | null = null;
const urls = new Map<string, string>();

const isPending = (j: RoomJob) => j.status === "queued" || j.status === "running";
const stem = (name: string) => name.replace(/\.[^.]+$/, "") || "Room";
// 128 random bits as hex; crypto.randomUUID only exists on HTTPS or localhost.
const newId = () =>
  Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");

function saveJobs(jobs: RoomJob[]) {
  const pending = jobs.filter(isPending).map(({ id, name }) => ({ id, name }));
  localStorage.setItem(JOBS_KEY, JSON.stringify(pending));
}

/** POST with upload progress (fetch can't report it). */
function postWithProgress(url: string, form: FormData, onProgress: (sent: number, total: number) => void) {
  return new Promise<Response>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", url);
    xhr.upload.onprogress = (e) => e.lengthComputable && onProgress(e.loaded, e.total);
    xhr.onload = () => resolve(new Response(xhr.responseText, { status: xhr.status, statusText: xhr.statusText }));
    xhr.onerror = () => reject(new Error("upload failed: network error"));
    xhr.send(form);
  });
}

export const useLocalRooms = create<State>()((set, get) => {
  const setJobs = (update: (jobs: RoomJob[]) => RoomJob[]) => {
    const jobs = update(get().jobs);
    saveJobs(jobs);
    set({ jobs });
  };

  /** Moves a finished room from the service into this browser, then deletes it there. */
  const collect = async (job: ServiceJob, name: string) => {
    const res = await fetch(`${API}/jobs/${job.id}/room.ply`, { cache: "no-store" });
    if (!res.ok) throw new Error(await errorText(res));
    const ply = await res.blob();
    const room: StoredRoom = {
      id: newId(),
      name,
      createdAt: Date.now(),
      points: job.points ?? 0,
      sizeMB: job.size_mb ?? ply.size / 2 ** 20,
      hasInferred: job.has_inferred,
      quality: job.quality,
      scale: job.scale,
      ply,
    };
    await roomStorage.put(room);
    set((s) => ({ rooms: [room, ...s.rooms] }));
    await fetch(`${API}/jobs/${job.id}`, { method: "DELETE" });
  };

  const poll = async () => {
    pollTimer = null;
    for (const job of get().jobs.filter(isPending)) {
      try {
        const res = await fetch(`${API}/jobs/${job.id}`, { cache: "no-store" });
        if (res.status === 404) throw new Error("The server no longer has this job (restarted or expired).");
        if (!res.ok) continue; // try again next round
        const state = (await res.json()) as ServiceJob;
        if (state.status === "succeeded") {
          await collect(state, job.name);
          setJobs((jobs) => jobs.filter((j) => j.id !== job.id));
        } else {
          const { status, stage, progress, error } = state;
          setJobs((jobs) => jobs.map((j) => (j.id === job.id ? { ...j, status, stage, progress, error } : j)));
        }
      } catch (e) {
        const error = e instanceof Error ? e.message : String(e);
        setJobs((jobs) => jobs.map((j) => (j.id === job.id ? { ...j, status: "failed", error } : j)));
      }
    }
    if (get().jobs.some(isPending) && !pollTimer) pollTimer = setTimeout(() => void poll(), POLL_MS);
  };

  return {
    rooms: [],
    jobs: [],
    upload: null,
    service: "unknown",

    load: async () => {
      const rooms = (await roomStorage.all()).sort((a, b) => b.createdAt - a.createdAt);
      const saved = JSON.parse(localStorage.getItem(JOBS_KEY) ?? "[]") as { id: string; name: string }[];
      const jobs = saved.map(
        ({ id, name }): RoomJob => ({ id, name, status: "queued", stage: "Waiting for the GPU", progress: 0, error: null }),
      );
      set({ rooms, jobs });
      fetch(`${API}/health`, { cache: "no-store" })
        .then((r) => set({ service: r.ok ? "online" : "offline" }))
        .catch(() => set({ service: "offline" }));
      if (jobs.length && !pollTimer) void poll();
    },

    createFromVideo: async (video, phoneHeight) => {
      const form = new FormData();
      // The service only needs the extension; the file name stays here.
      form.set("video", video, `video${/\.[^.]+$/.exec(video.name)?.[0] ?? ".mp4"}`);
      if (phoneHeight) form.set("phone_height", String(phoneHeight));
      set({ upload: { name: video.name, sent: 0, total: video.size } });
      try {
        const res = await postWithProgress(`${API}/jobs`, form, (sent, total) =>
          set({ upload: { name: video.name, sent, total } }),
        );
        if (!res.ok) throw new Error(await errorText(res));
        const { id, status, stage, progress, error } = (await res.json()) as ServiceJob;
        setJobs((jobs) => [{ id, name: stem(video.name), status, stage, progress, error }, ...jobs]);
        set({ service: "online" });
        if (!pollTimer) pollTimer = setTimeout(() => void poll(), POLL_MS);
      } finally {
        set({ upload: null });
      }
    },

    openPly: async (file) => {
      const { points, hasInferred } = await plyHeader(file);
      const room: StoredRoom = {
        id: newId(),
        name: stem(file.name),
        createdAt: Date.now(),
        points,
        sizeMB: file.size / 2 ** 20,
        hasInferred,
        quality: null,
        scale: null,
        ply: file,
      };
      await roomStorage.put(room);
      set((s) => ({ rooms: [room, ...s.rooms] }));
      return room;
    },

    setLayout: async (id, layout) => {
      const room = get().rooms.find((r) => r.id === id);
      if (!room || room.layout === layout) return;
      const updated = { ...room, layout };
      await roomStorage.put(updated);
      set((s) => ({ rooms: s.rooms.map((r) => (r.id === id ? updated : r)) }));
    },

    remove: async (id) => {
      await roomStorage.remove(id);
      const url = urls.get(id);
      if (url) URL.revokeObjectURL(url);
      urls.delete(id);
      set((s) => ({ rooms: s.rooms.filter((r) => r.id !== id) }));
      // Module C may still hold its temporary copy; drop it now rather than when it expires.
      void fetch(`/api/module-c/rooms/${id}`, { method: "DELETE" }).catch(() => undefined);
    },

    dismissJob: (id) => {
      setJobs((jobs) => jobs.filter((j) => j.id !== id));
      void fetch(`${API}/jobs/${id}`, { method: "DELETE" }).catch(() => undefined);
    },
  };
});

/** An object URL for the room's PLY (made once per room). */
function roomUrl(room: StoredRoom): string {
  let url = urls.get(room.id);
  if (!url) {
    url = URL.createObjectURL(room.ply);
    urls.set(room.id, url);
  }
  return url;
}

export function toSceneInfo(room: StoredRoom): SceneInfo {
  return {
    id: room.id,
    name: room.name,
    url: roomUrl(room),
    points: room.points,
    sizeMB: room.sizeMB,
    hasInferred: room.hasInferred,
    reportDir: null,
    report: { quality: room.quality, scale: room.scale },
    // Module C borrows a reduced copy under the same id (store/placementChat.ts).
    placementRoom: room.id,
    local: true,
  };
}

/** Saves the room's PLY to the user's disk. */
export function downloadRoom(room: StoredRoom) {
  const a = document.createElement("a");
  a.href = roomUrl(room);
  a.download = `${room.name}.ply`;
  a.click();
}
