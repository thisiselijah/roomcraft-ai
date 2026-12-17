"use client";

import { useEffect, useRef, useState, type ReactNode } from "react";
import { AlertTriangle, Box, Download, FolderOpen, Loader2, RotateCcw, Trash2, Upload, X } from "lucide-react";
import { Section, Segmented, Slider, Toggle } from "@/components/ui/controls";
import { useViewerStore, type BackgroundMode, type PointShape } from "@/store/viewer";
import { useObjectStore } from "@/store/objects";
import ExportSection from "./ExportSection";
import {
  DEFAULT_SCENE_ID,
  getScene,
  SCENES,
  type SceneInfo,
  type SceneQuality,
  type SceneScale,
} from "@/lib/sceneCatalog";
import { downloadRoom, toSceneInfo, useLocalRooms, type RoomJob } from "@/store/localRooms";
import type { StoredRoom } from "@/lib/roomStorage";

// Scan choice and display settings drive the 3D view via the viewer store;
// grid, move speed and reset view are UI only. The user's own rooms (from a
// video, via Module A, or a saved .ply) are kept in this browser.

const BACKGROUND_OPTIONS = ["Dark", "Light"] as const;
const SHAPE_OPTIONS = ["Square", "Disc"] as const;

export default function ScenePanel() {
  const sceneId = useViewerStore((s) => s.sceneId);
  const setSceneId = useViewerStore((s) => s.setSceneId);
  const clearObjects = useObjectStore((s) => s.clear);
  const objectCount = useObjectStore((s) => s.objects.length);
  const scene = getScene(sceneId);
  const pointShape = useViewerStore((s) => s.pointShape);
  const setPointShape = useViewerStore((s) => s.setPointShape);
  const analysis = useViewerStore((s) => s.analysis);
  const pointScale = useViewerStore((s) => s.pointScale);
  const setPointScale = useViewerStore((s) => s.setPointScale);
  const [showGrid, setShowGrid] = useState(true);
  const showInferred = useViewerStore((s) => s.showInferred);
  const setShowInferred = useViewerStore((s) => s.setShowInferred);
  const background = useViewerStore((s) => s.background);
  const setBackground = useViewerStore((s) => s.setBackground);
  const [moveSpeed, setMoveSpeed] = useState(3);
  const rooms = useLocalRooms((s) => s.rooms);
  const jobs = useLocalRooms((s) => s.jobs);
  const loadRooms = useLocalRooms((s) => s.load);

  useEffect(() => {
    void loadRooms();
  }, [loadRooms]);

  const choose = (id: string) => {
    if (id === sceneId) return;
    // Placed furniture belongs to a room; start the new scan empty.
    clearObjects();
    setSceneId(id);
  };

  return (
    <div>
      <Section title="Scans">
        <ul className="space-y-1.5">
          {jobs.map((j) => (
            <li key={j.id}>
              <JobRow job={j} />
            </li>
          ))}
          {rooms.map((r) => (
            <li key={r.id}>
              <LocalRoomRow room={r} active={r.id === sceneId} onChoose={() => choose(r.id)} />
            </li>
          ))}
          {SCENES.map((s) => (
            <li key={s.id}>
              <ScanButton scene={s} active={s.id === sceneId} onClick={() => choose(s.id)} />
            </li>
          ))}
        </ul>
        {objectCount > 0 && (
          <p className="text-xs text-zinc-500">Switching scans removes the furniture placed in this one.</p>
        )}
        <SceneReport scene={scene} />
        <AddRoom onOpened={choose} />
      </Section>

      <ExportSection />

      <Section title="Display">
        <Slider
          label="Point size"
          value={pointScale}
          min={0.5}
          max={2}
          step={0.1}
          unit="×"
          onChange={setPointScale}
        />
        <div className="flex items-center justify-between gap-3 text-sm text-zinc-300">
          Point shape
          <div className="w-36">
            <Segmented
              label="Point shape"
              value={pointShape === "disc" ? "Disc" : "Square"}
              options={SHAPE_OPTIONS}
              onChange={(v) => setPointShape(v.toLowerCase() as PointShape)}
            />
          </div>
        </div>
        {pointShape === "disc" && analysis.status === "running" && (
          <p className="text-xs text-zinc-500">Analyzing points…</p>
        )}
        {pointShape === "disc" && analysis.status === "error" && (
          <p className="text-xs text-zinc-500">Analysis failed; showing squares.</p>
        )}
        <Toggle label="Show grid" checked={showGrid} onChange={setShowGrid} />
        {scene.hasInferred && (
          <Toggle label="Show inferred points" checked={showInferred} onChange={setShowInferred} />
        )}
        <div className="flex items-center justify-between gap-3 text-sm text-zinc-300">
          Background
          <div className="w-32">
            <Segmented
              label="Background"
              value={background === "dark" ? "Dark" : "Light"}
              options={BACKGROUND_OPTIONS}
              onChange={(v) => setBackground(v.toLowerCase() as BackgroundMode)}
            />
          </div>
        </div>
      </Section>

      <Section title="Camera">
        <Slider
          label="Move speed"
          value={moveSpeed}
          min={1}
          max={10}
          step={0.5}
          unit=" m/s"
          onChange={setMoveSpeed}
        />
        <button
          type="button"
          className="flex w-full items-center justify-center gap-2 rounded-md bg-zinc-800 px-3 py-2 text-sm text-zinc-200 transition-colors hover:bg-zinc-700"
        >
          <RotateCcw className="size-4" aria-hidden />
          Reset view
        </button>
      </Section>
    </div>
  );
}

function ScanButton({ scene, active, onClick }: { scene: SceneInfo; active: boolean; onClick: () => void }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      className={`flex w-full items-center gap-3 rounded-md border px-3 py-2 text-left transition-colors ${
        active ? "border-indigo-500/60 bg-indigo-500/10" : "border-zinc-800 hover:border-zinc-700 hover:bg-zinc-900"
      }`}
    >
      <Box className="size-4 shrink-0 text-indigo-400" aria-hidden />
      <span className="min-w-0">
        <span className="block truncate text-sm text-zinc-100">{scene.name}</span>
        <span className="block text-xs text-zinc-500">
          {formatPoints(scene.points)} points · {scene.sizeMB.toFixed(1)} MB
        </span>
      </span>
    </button>
  );
}

/** A room kept in this browser, with save and delete on hover. */
function LocalRoomRow({ room, active, onChoose }: { room: StoredRoom; active: boolean; onChoose: () => void }) {
  const remove = useLocalRooms((s) => s.remove);
  const sceneId = useViewerStore((s) => s.sceneId);
  const setSceneId = useViewerStore((s) => s.setSceneId);
  const clearObjects = useObjectStore((s) => s.clear);
  const [error, setError] = useState<string | null>(null);

  const onDelete = async () => {
    if (!window.confirm(`Delete ${room.name} from this computer? Save it as .ply first to keep it.`)) return;
    setError(null);
    try {
      if (sceneId === room.id) {
        clearObjects();
        setSceneId(DEFAULT_SCENE_ID);
      }
      await remove(room.id);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  return (
    <div className="group relative">
      <ScanButton scene={toSceneInfo(room)} active={active} onClick={onChoose} />
      <div className="absolute top-2 right-2 flex gap-0.5 opacity-0 transition group-hover:opacity-100 focus-within:opacity-100">
        <RowAction label={`Save ${room.name} as .ply`} onClick={() => downloadRoom(room)}>
          <Download className="size-3.5" aria-hidden />
        </RowAction>
        <RowAction label={`Delete ${room.name}`} danger onClick={onDelete}>
          <Trash2 className="size-3.5" aria-hidden />
        </RowAction>
      </div>
      {error && <p className="mt-1 text-xs text-rose-400">{error}</p>}
    </div>
  );
}

/** A video Module A is turning into a room. */
function JobRow({ job }: { job: RoomJob }) {
  const dismiss = useLocalRooms((s) => s.dismissJob);
  const failed = job.status === "failed";
  return (
    <div className="flex items-center gap-3 rounded-md border border-zinc-800 px-3 py-2">
      {failed ? (
        <AlertTriangle className="size-4 shrink-0 text-rose-400" aria-hidden />
      ) : (
        <Loader2 className="size-4 shrink-0 animate-spin text-indigo-400" aria-hidden />
      )}
      <span className="min-w-0 flex-1">
        <span className="block truncate text-sm text-zinc-100">{job.name}</span>
        {failed ? (
          <span className="block text-xs text-rose-400">{job.error ?? "Reconstruction failed"}</span>
        ) : (
          <>
            <span className="block truncate text-xs text-zinc-500">{job.stage}…</span>
            <ProgressBar value={job.progress} />
          </>
        )}
      </span>
      {failed && (
        <RowAction label="Dismiss" onClick={() => dismiss(job.id)}>
          <X className="size-3.5" aria-hidden />
        </RowAction>
      )}
    </div>
  );
}

function RowAction({
  label,
  danger,
  onClick,
  children,
}: {
  label: string;
  danger?: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      title={label}
      className={`rounded bg-zinc-900/80 p-1 text-zinc-400 transition-colors ${
        danger ? "hover:bg-rose-500/20 hover:text-rose-300" : "hover:bg-zinc-700 hover:text-zinc-100"
      }`}
    >
      {children}
      <span className="sr-only">{label}</span>
    </button>
  );
}

function ProgressBar({ value }: { value: number }) {
  return (
    <span className="mt-1.5 block h-1 overflow-hidden rounded-full bg-zinc-800">
      <span
        className="block h-full rounded-full bg-indigo-500 transition-[width] duration-500"
        style={{ width: `${Math.round(Math.min(1, Math.max(0, value)) * 100)}%` }}
      />
    </span>
  );
}

/** A room from a phone video (built by Module A) or from a .ply saved earlier. */
function AddRoom({ onOpened }: { onOpened: (id: string) => void }) {
  const createFromVideo = useLocalRooms((s) => s.createFromVideo);
  const openPly = useLocalRooms((s) => s.openPly);
  const upload = useLocalRooms((s) => s.upload);
  const service = useLocalRooms((s) => s.service);
  const videoRef = useRef<HTMLInputElement>(null);
  const plyRef = useRef<HTMLInputElement>(null);
  const [error, setError] = useState<string | null>(null);

  const handle = async (action: () => Promise<void>) => {
    setError(null);
    try {
      await action();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };
  const button =
    "flex items-center justify-center gap-2 rounded-md border border-dashed border-zinc-700 px-2 py-2 text-sm whitespace-nowrap text-zinc-400 transition-colors enabled:hover:border-zinc-500 enabled:hover:text-zinc-200 disabled:cursor-not-allowed disabled:opacity-50";

  return (
    <div className="space-y-1.5">
      <input
        ref={videoRef}
        type="file"
        accept="video/*"
        className="hidden"
        onChange={(e) => {
          const file = e.target.files?.[0];
          e.target.value = ""; // the same file can be picked again
          if (file) void handle(() => createFromVideo(file));
        }}
      />
      <input
        ref={plyRef}
        type="file"
        accept=".ply"
        className="hidden"
        onChange={(e) => {
          const file = e.target.files?.[0];
          e.target.value = "";
          if (file) void handle(async () => onOpened((await openPly(file)).id));
        }}
      />
      <div className="grid grid-cols-2 gap-1.5">
        <button
          type="button"
          disabled={!!upload || service === "offline"}
          onClick={() => videoRef.current?.click()}
          title={
            service === "offline"
              ? "Module A service offline"
              : "A phone video of the room (landscape, walk around it); the server builds the room and keeps nothing"
          }
          className={button}
        >
          {upload ? <Loader2 className="size-4 animate-spin" aria-hidden /> : <Upload className="size-4" aria-hidden />}
          {upload ? `${Math.round((upload.sent / Math.max(1, upload.total)) * 100)}%` : "Video"}
        </button>
        <button type="button" onClick={() => plyRef.current?.click()} title="A room saved as .ply" className={button}>
          <FolderOpen className="size-4" aria-hidden />
          Open .ply
        </button>
      </div>
      {upload && <ProgressBar value={upload.sent / Math.max(1, upload.total)} />}
      <p className="text-xs text-zinc-500">
        Your rooms stay on this computer{service === "offline" ? " · Module A service offline" : ""}.
      </p>
      {error && <p className="text-xs text-rose-400">{error}</p>}
    </div>
  );
}

function formatPoints(n: number): string {
  return n >= 1e6 ? `${(n / 1e6).toFixed(2)}M` : `${Math.round(n / 1e3)}k`;
}

const GRADE_COLORS: Record<string, string> = {
  good: "text-emerald-400",
  fair: "text-amber-300",
  poor: "text-rose-400",
};

type Report = { sceneId: string; quality: SceneQuality | null; scale: SceneScale | null };

/** Quality and scale summary from the scan's module A reports. */
function SceneReport({ scene }: { scene: SceneInfo }) {
  const [report, setReport] = useState<Report | null>(null);

  const { id, reportDir: dir } = scene;
  useEffect(() => {
    if (!dir) return;
    let cancelled = false;
    const load = <T,>(file: string) =>
      fetch(`${dir}/${file}`)
        .then((r) => (r.ok ? (r.json() as Promise<T>) : null))
        .catch(() => null);
    Promise.all([load<SceneQuality>("quality.json"), load<SceneScale>("scale.json")]).then(
      ([quality, scale]) => {
        if (!cancelled) setReport({ sceneId: id, quality, scale });
      },
    );
    return () => {
      cancelled = true;
    };
  }, [id, dir]);

  const fetched = scene.reportDir && report?.sceneId === scene.id ? report : null;
  const { quality, scale } = scene.report ?? fetched ?? { quality: null, scale: null };
  if (!quality && !scale) return null;
  const extent = scale?.extent_m;

  return (
    <div className="space-y-1.5 rounded-md border border-zinc-800 px-3 py-2 text-xs text-zinc-400">
      {quality && (
        <p>
          Quality{" "}
          <span className={`font-medium ${GRADE_COLORS[quality.overall] ?? "text-zinc-200"}`}>
            {quality.overall}
          </span>
          {quality.metrics.coverage_pct !== undefined && <> · coverage {quality.metrics.coverage_pct}%</>}
          {quality.metrics.floor_sd_cm !== undefined && <> · floor ±{quality.metrics.floor_sd_cm} cm</>}
        </p>
      )}
      {extent && (
        <p className="font-mono text-[11px]">
          {extent.x.toFixed(2)} × {extent.y.toFixed(2)} × {extent.z.toFixed(2)} m
        </p>
      )}
      {quality?.hints && quality.hints.length > 0 && (
        <details className="text-zinc-500">
          <summary className="cursor-pointer text-zinc-400 hover:text-zinc-200">
            Capture tips ({quality.hints.length})
          </summary>
          <ul className="mt-1 list-disc space-y-1 pl-4 leading-4">
            {quality.hints.map((h) => (
              <li key={h}>{h}</li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
