"use client";

import { useEffect, useState, type DragEvent } from "react";
import { Check, Film, Loader2, Upload, X } from "lucide-react";
import { SCENES } from "@/lib/sceneCatalog";
import { useObjectStore } from "@/store/objects";
import { useViewerStore } from "@/store/viewer";

/** Frames shown along the clip, besides the poster. */
const STRIP_FRAMES = 6;
/** Where the poster frame is taken, as a fraction of the clip (a quarter in: past any fumbled start). */
const POSTER_AT = 0.25;
/**
 * Demo reconstruction: Module A (video → room) isn't in this repository, so
 * after the preview these stages play out and the fromUpload scan appears in
 * the list and opens, standing in for the room reconstructed from the video.
 */
const RECONSTRUCTION_STAGES = ["Extracting frames", "Estimating camera poses", "Fusing point cloud", "Building room mesh"];
const RECONSTRUCTION_MS = 4200;
const RECONSTRUCTED = SCENES.find((s) => s.fromUpload) ?? null;
/** Longest side of the extracted frames, in pixels. */
const FRAME_SIZE = 480;

type Preview = {
  file: File;
  url: string;
  status: "loading" | "ready" | "error";
  poster?: string;
  frames: string[];
  duration?: number;
  width?: number;
  height?: number;
  error?: string;
};

/**
 * A room scan video, previewed in the browser: a poster frame, a strip of
 * frames along the clip, and its size, length and resolution. Nothing is
 * uploaded. Turning a video into a room point cloud is Module A's job, which
 * isn't part of this repository yet: for demos, a short staged
 * "reconstruction" then reveals and opens the fromUpload scan (room_dense).
 */
export default function UploadScan() {
  const [preview, setPreview] = useState<Preview | null>(null);
  const [dragging, setDragging] = useState(false);
  const [playing, setPlaying] = useState(false);
  // Demo reconstruction progress, 0..1, null before the preview is ready.
  const [progress, setProgress] = useState<number | null>(null);
  const revealScene = useViewerStore((s) => s.revealScene);
  const setSceneId = useViewerStore((s) => s.setSceneId);
  const clearObjects = useObjectStore((s) => s.clear);

  const ready = preview?.status === "ready" ? preview.url : null;
  useEffect(() => {
    if (!ready || !RECONSTRUCTED) return;
    const start = performance.now();
    const timer = setInterval(() => {
      const t = Math.min(1, (performance.now() - start) / RECONSTRUCTION_MS);
      setProgress(t);
      if (t >= 1) {
        clearInterval(timer);
        revealScene(RECONSTRUCTED.id);
        clearObjects(); // furniture belongs to the room it was placed in
        setSceneId(RECONSTRUCTED.id);
      }
    }, 50);
    return () => clearInterval(timer);
  }, [ready, revealScene, setSceneId, clearObjects]);

  // Release the object URL when the video changes or the panel goes away.
  const url = preview?.url;
  useEffect(() => () => {
    if (url) URL.revokeObjectURL(url);
  }, [url]);

  const choose = (file: File | null) => {
    setPlaying(false);
    setProgress(null);
    if (!file) return setPreview(null);
    if (!file.type.startsWith("video/") && !/\.(mov|mp4|m4v|webm)$/i.test(file.name)) {
      setPreview({ file, url: "", status: "error", frames: [], error: "Not a video file." });
      return;
    }
    const objectUrl = URL.createObjectURL(file);
    setPreview({ file, url: objectUrl, status: "loading", frames: [] });
    const times = [POSTER_AT, ...Array.from({ length: STRIP_FRAMES }, (_, i) => (i + 0.5) / STRIP_FRAMES)];
    extractFrames(objectUrl, times).then(
      ({ frames, duration, width, height }) =>
        setPreview((p) =>
          p?.url === objectUrl
            ? { ...p, status: "ready", poster: frames[0], frames: frames.slice(1), duration, width, height }
            : p,
        ),
      (err: unknown) =>
        setPreview((p) =>
          p?.url === objectUrl
            ? { ...p, status: "error", error: err instanceof Error ? err.message : String(err) }
            : p,
        ),
    );
  };

  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setDragging(false);
    choose(e.dataTransfer.files?.[0] ?? null);
  };

  if (!preview) {
    return (
      <label
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={onDrop}
        className={`flex w-full cursor-pointer items-center justify-center gap-2 rounded-md border border-dashed px-3 py-2 text-sm transition-colors ${
          dragging
            ? "border-indigo-400 bg-indigo-500/10 text-indigo-200"
            : "border-zinc-700 text-zinc-400 hover:border-zinc-500 hover:text-zinc-200"
        }`}
      >
        <Upload className="size-4" aria-hidden />
        Upload scan video
        <input
          type="file"
          accept="video/*,.mov,.mp4,.m4v,.webm"
          className="sr-only"
          onChange={(e) => {
            choose(e.target.files?.[0] ?? null);
            e.target.value = ""; // allow choosing the same file again
          }}
        />
      </label>
    );
  }

  const { file, status, poster, frames, duration, width, height, error } = preview;
  return (
    <div
      className="space-y-2 rounded-md border border-zinc-800 bg-zinc-900/60 p-2"
      onDragOver={(e) => e.preventDefault()}
      onDrop={onDrop}
    >
      <div className="relative aspect-video overflow-hidden rounded bg-zinc-950">
        {playing && preview.url ? (
          <video src={preview.url} controls autoPlay playsInline className="size-full object-contain" />
        ) : status === "ready" && poster ? (
          <button
            type="button"
            onClick={() => setPlaying(true)}
            title="Play"
            className="group block size-full"
          >
            {/* Frames are data URLs drawn from the local video. */}
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={poster} alt={`${file.name} preview`} className="size-full object-contain" />
            <span className="absolute inset-0 flex items-center justify-center bg-black/0 transition-colors group-hover:bg-black/30">
              <span className="rounded-full bg-black/60 p-2 opacity-80 group-hover:opacity-100">
                <Film className="size-4 text-white" aria-hidden />
              </span>
            </span>
          </button>
        ) : (
          <div className="flex size-full items-center justify-center text-xs text-zinc-500">
            {status === "loading" ? (
              <Loader2 className="size-5 animate-spin" aria-label="Reading video" />
            ) : (
              <span className="px-3 text-center text-rose-300">{error}</span>
            )}
          </div>
        )}
        <button
          type="button"
          onClick={() => choose(null)}
          title="Remove"
          className="absolute top-1 right-1 rounded bg-black/60 p-1 text-zinc-300 hover:text-white"
        >
          <X className="size-3.5" aria-hidden />
          <span className="sr-only">Remove video</span>
        </button>
      </div>

      {frames.length > 0 && (
        <div className="grid grid-cols-6 gap-1">
          {frames.map((src, i) => (
            // eslint-disable-next-line @next/next/no-img-element
            <img key={i} src={src} alt="" className="aspect-square w-full rounded-sm bg-zinc-950 object-cover" />
          ))}
        </div>
      )}

      {progress !== null && RECONSTRUCTED && (
        <div className="space-y-1 text-xs">
          <div className="flex items-center gap-1.5 text-zinc-300">
            {progress < 1 ? (
              <Loader2 className="size-3.5 animate-spin text-indigo-400" aria-hidden />
            ) : (
              <Check className="size-3.5 text-emerald-400" aria-hidden />
            )}
            {progress < 1
              ? RECONSTRUCTION_STAGES[Math.min(RECONSTRUCTION_STAGES.length - 1, Math.floor(progress * RECONSTRUCTION_STAGES.length))]
              : `${RECONSTRUCTED.name} ready`}
          </div>
          <div className="h-1 overflow-hidden rounded bg-zinc-800">
            <div
              className={`h-full rounded ${progress < 1 ? "bg-indigo-500" : "bg-emerald-500"}`}
              style={{ width: `${Math.round(progress * 100)}%` }}
            />
          </div>
        </div>
      )}

      <div className="min-w-0 text-xs">
        <div className="truncate text-zinc-200">{file.name}</div>
        <div className="text-zinc-500">
          {formatSize(file.size)}
          {duration !== undefined && ` · ${formatDuration(duration)}`}
          {width && height ? ` · ${width}×${height}` : ""}
        </div>
      </div>
    </div>
  );
}

/** Frames at the given times (fractions of the clip's duration), as JPEG data URLs. */
async function extractFrames(
  url: string,
  times: number[],
): Promise<{ frames: string[]; duration: number; width: number; height: number }> {
  const video = document.createElement("video");
  video.muted = true;
  video.playsInline = true;
  video.preload = "auto";
  video.src = url;
  await waitFor(video, "loadeddata", "This browser can't decode this video.");
  const { duration, videoWidth: width, videoHeight: height } = video;
  if (!width || !height || !Number.isFinite(duration)) throw new Error("This browser can't decode this video.");

  const scale = Math.min(1, FRAME_SIZE / Math.max(width, height));
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(width * scale);
  canvas.height = Math.round(height * scale);
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("Can't draw video frames.");

  const frames: string[] = [];
  for (const at of times) {
    video.currentTime = duration * at;
    await waitFor(video, "seeked", "Seeking in the video failed.");
    ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
    frames.push(canvas.toDataURL("image/jpeg", 0.8));
  }
  video.removeAttribute("src");
  video.load();
  return { frames, duration, width, height };
}

function waitFor(video: HTMLVideoElement, event: "loadeddata" | "seeked", message: string): Promise<void> {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => done(new Error(message)), 15_000);
    const onEvent = () => done();
    const onError = () => done(new Error(message));
    function done(err?: Error) {
      clearTimeout(timer);
      video.removeEventListener(event, onEvent);
      video.removeEventListener("error", onError);
      if (err) reject(err);
      else resolve();
    }
    video.addEventListener(event, onEvent);
    video.addEventListener("error", onError);
  });
}

function formatSize(bytes: number): string {
  return bytes >= 1e9 ? `${(bytes / 1e9).toFixed(2)} GB` : `${(bytes / 1e6).toFixed(1)} MB`;
}

function formatDuration(seconds: number): string {
  const s = Math.round(seconds);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}
