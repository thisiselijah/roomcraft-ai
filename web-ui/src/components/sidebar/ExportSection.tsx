"use client";

import { useState } from "react";
import { Download, Loader2, PackageOpen } from "lucide-react";
import { Section } from "@/components/ui/controls";
import { exportScene } from "@/lib/exportScene";
import { exportFileUrl, type ExportResult } from "@/store/generatedFurniture";
import { useObjectStore } from "@/store/objects";
import { useViewerStore } from "@/store/viewer";
import { getScene } from "@/lib/sceneCatalog";

/**
 * Room + placed furniture as one PLY (Module B's merge_with_module_a.py). Module B
 * merges on its server, so it only exports bundled scans: the user's own rooms
 * are never uploaded whole.
 */
export default function ExportSection() {
  const count = useObjectStore((s) => s.objects.filter((o) => o.visible).length);
  const local = !!getScene(useViewerStore((s) => s.sceneId)).local;
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<ExportResult | null>(null);
  const [error, setError] = useState<string | null>(null);

  const run = async () => {
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      setResult(await exportScene());
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Section title="Export">
      <button
        type="button"
        onClick={run}
        disabled={busy || count === 0 || local}
        className="flex w-full items-center justify-center gap-2 rounded-md bg-zinc-800 px-3 py-2 text-sm text-zinc-200 transition-colors hover:bg-zinc-700 disabled:cursor-not-allowed disabled:text-zinc-500"
      >
        {busy ? <Loader2 className="size-4 animate-spin" aria-hidden /> : <PackageOpen className="size-4" aria-hidden />}
        Export room + {count} object{count === 1 ? "" : "s"}
      </button>
      {local && (
        <p className="text-xs text-zinc-500">Export merges on the server, so it isn&apos;t offered for your own rooms.</p>
      )}
      {error && <p className="text-xs text-rose-400">{error}</p>}
      {result && (
        <div className="space-y-1.5 text-xs text-zinc-400">
          <p>
            {result.point_count.toLocaleString()} points · {result.objects} furniture part{result.objects === 1 ? "" : "s"}
          </p>
          <div className="flex flex-wrap gap-1.5">
            {[
              { label: "Merged PLY", path: result.ply },
              { label: "Transforms", path: result.manifest },
            ].map((f) => (
              <a
                key={f.path}
                href={exportFileUrl(result.id, f.path)}
                download
                className="flex items-center gap-1 rounded bg-zinc-800 px-2 py-1 text-[11px] text-zinc-300 hover:bg-zinc-700"
              >
                <Download className="size-3" aria-hidden />
                {f.label}
              </a>
            ))}
          </div>
        </div>
      )}
    </Section>
  );
}
