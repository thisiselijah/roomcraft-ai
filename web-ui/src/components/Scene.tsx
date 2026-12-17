"use client";

import { Suspense, useState } from "react";
import { Canvas } from "@react-three/fiber";
import { Grid, Loader, KeyboardControls } from "@react-three/drei";
import { CircleHelp } from "lucide-react";
import LoadBoundary from "./LoadBoundary";
import PointCloud from "./PointCloud";
import FlyControls, { moveKeyMap } from "./FlyControls";
import ObjectToolbar from "./objects/ObjectToolbar";
import PlacedObjects from "./objects/PlacedObjects";
import { BACKGROUND_THEMES, useViewerStore } from "@/store/viewer";
import { useObjectStore } from "@/store/objects";
import { getScene } from "@/lib/sceneCatalog";

export default function Scene() {
  const mode = useViewerStore((s) => s.background);
  const theme = BACKGROUND_THEMES[mode];
  const select = useObjectStore((s) => s.select);
  const scene = getScene(useViewerStore((s) => s.sceneId));
  const showInferred = useViewerStore((s) => s.showInferred);
  const [failedId, setFailedId] = useState<string | null>(null);

  return (
    <KeyboardControls map={moveKeyMap}>
      <Canvas
        camera={{ position: [10, 10, 12], fov: 50, near: 0.05, far: 200 }}
        // A left click on empty space (not a drag) clears the selection.
        onPointerMissed={(e) => e.button === 0 && select(null)}
      >
        <color attach="background" args={[theme.background]} />
        <LoadBoundary key={scene.id} onError={() => setFailedId(scene.id)}>
          <Suspense fallback={null}>
            <PointCloud url={scene.url} showInferred={showInferred} />
          </Suspense>
        </LoadBoundary>
        <PlacedObjects />
        <Grid
          infiniteGrid
          cellSize={0.5}
          sectionSize={2}
          fadeDistance={40}
          cellColor={theme.gridCell}
          sectionColor={theme.gridSection}
        />
        <FlyControls initialTarget={[0, 1, 0]} speed={3} />
      </Canvas>
      {/* Download progress overlay (DOM, outside the canvas) */}
      <Loader />
      {failedId === scene.id && (
        <div
          role="alert"
          className="absolute top-3 left-1/2 -translate-x-1/2 rounded-md bg-red-950/80 px-3 py-2 text-sm text-red-100"
        >
          Couldn&apos;t load {scene.name}. The file may be missing on this server.
        </div>
      )}
      <ObjectToolbar />
      {/* Controls help: hidden until the icon is hovered (or focused, for touch/keyboard). */}
      <div className="group absolute bottom-3 left-3">
        <button
          type="button"
          aria-describedby="controls-help"
          className={`flex size-8 items-center justify-center rounded-md transition-colors ${
            mode === "dark"
              ? "bg-black/60 text-zinc-400 hover:text-zinc-100"
              : "bg-white/75 text-zinc-500 shadow hover:text-zinc-900"
          }`}
        >
          <CircleHelp className="size-4" aria-hidden />
          <span className="sr-only">Show controls</span>
        </button>
        <div
          id="controls-help"
          role="tooltip"
          className={`invisible absolute bottom-full left-0 mb-2 w-max rounded mobile:w-64 px-3 py-2 font-mono text-xs leading-5 opacity-0 transition-opacity duration-150 group-focus-within:visible group-focus-within:opacity-100 group-hover:visible group-hover:opacity-100 ${
            mode === "dark" ? "bg-black/75 text-zinc-300" : "bg-white/90 text-zinc-700 shadow"
          }`}
        >
          <span className="hidden mobile:block">
            單指拖曳 轉動視角
            <br />
            雙指縮放 前進 / 後退
            <br />
            雙指拖曳 平移
            <br />
            點家具 選取 · 拖曳家具 移動
            <br />
            選取後用下方按鈕 旋轉 / 升降（可按住）
          </span>
          <span className="mobile:hidden">
            WASD / 方向鍵 移動 · E / Space 上升 · Q 下降 · Shift 加速
            <br />
            左鍵拖曳 轉動視角 · 右鍵拖曳 平移 · 滾輪 前進 / 後退
            <br />
            點選家具 選取 · 拖曳家具 移動 · Shift+拖曳 或 PageUp / PageDown 升降 · R / Shift+R 旋轉 90°
            <br />
            F 看向選取 · Delete 刪除 · Esc 取消選取
          </span>
        </div>
      </div>
    </KeyboardControls>
  );
}
