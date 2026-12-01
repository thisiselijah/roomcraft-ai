import { create } from "zustand";

export type BackgroundMode = "dark" | "light";

/** Colors for the 3D view per background mode. */
export const BACKGROUND_THEMES: Record<
  BackgroundMode,
  { background: string; gridCell: string; gridSection: string }
> = {
  dark: { background: "#111111", gridCell: "#3f3f46", gridSection: "#6366f1" },
  light: { background: "#f4f3f0", gridCell: "#d6d4cf", gridSection: "#a5b4fc" },
};

type Vec3 = [number, number, number];

/** A camera pose in world coordinates (Y-up, floor at y = 0). */
export type CameraView = { position: Vec3; target: Vec3 };

/** What the sidebar shows about the point analysis. */
export type AnalysisInfo =
  | { status: "idle" | "running" | "error" }
  | {
      status: "ready";
      ms: number;
      /** Median Voronoi coverage radius (m) and as a multiple of spacing. */
      medianRadius: number;
      radiusOverSpacing: number;
    };

/**
 * "mesh": the display GLB rebuilt from the scan (falls back to discs without one);
 * "disc": Voronoi-sized discs (crisp, gap-free); "square": plain GL points.
 */
export type RenderMode = "mesh" | "disc" | "square";

type ViewerState = {
  /** Active room scan (see lib/sceneCatalog.ts). */
  /** Null until a scan is chosen: the view starts as an empty canvas. */
  sceneId: string | null;
  /** fromUpload scans already "reconstructed" from an uploaded video (listed from then on). */
  revealedScenes: string[];
  revealScene: (id: string) => void;
  setSceneId: (id: string) => void;
  /** Show inferred (hole-filling) points; off keeps measured points only. */
  showInferred: boolean;
  setShowInferred: (show: boolean) => void;
  renderMode: RenderMode;
  setRenderMode: (mode: RenderMode) => void;
  /** Blender-baked lighting / AO on display meshes (scripts/bake_lighting.py). */
  bakedLighting: boolean;
  setBakedLighting: (on: boolean) => void;
  /** Hide the room's ceiling (dollhouse view from above; walls and furniture stay). */
  cutaway: boolean;
  setCutaway: (on: boolean) => void;
  /** Oblique view from above the whole room; null until the scan has loaded. */
  overviewView: CameraView | null;
  setOverviewView: (view: CameraView | null) => void;
  /** Ask the camera to jump to a view (handled by FlyControls). */
  viewRequest: { view: CameraView; nonce: number } | null;
  requestView: (view: CameraView) => void;
  analysis: AnalysisInfo;
  setAnalysis: (info: AnalysisInfo) => void;
  /** Multiplier on the auto-estimated point size. */
  pointScale: number;
  setPointScale: (scale: number) => void;
  background: BackgroundMode;
  setBackground: (mode: BackgroundMode) => void;
  /**
   * Translation from scan coordinates (Z-up) to the world: world =
   * (x, z, -y) + sceneOffset. Null until the scan has loaded.
   */
  sceneOffset: Vec3 | null;
  setSceneOffset: (offset: Vec3 | null) => void;
  /** Ask the camera to look at a world point (handled by FlyControls). */
  focusRequest: { target: Vec3; nonce: number } | null;
  focusOn: (target: Vec3) => void;
  /** Starting view computed from the loaded scan; null until it has loaded. */
  homeView: CameraView | null;
  setHomeView: (view: CameraView | null) => void;
};

/** Viewer settings shared between the UI panels and the 3D scene. */
export const useViewerStore = create<ViewerState>()((set) => ({
  sceneId: null,
  revealedScenes: [],
  revealScene: (id) => set((s) => ({ revealedScenes: s.revealedScenes.includes(id) ? s.revealedScenes : [...s.revealedScenes, id] })),
  setSceneId: (sceneId) => set({ sceneId }),
  showInferred: true,
  setShowInferred: (showInferred) => set({ showInferred }),
  renderMode: "mesh",
  setRenderMode: (renderMode) => set({ renderMode }),
  bakedLighting: true,
  setBakedLighting: (bakedLighting) => set({ bakedLighting }),
  cutaway: false,
  setCutaway: (cutaway) => set({ cutaway }),
  overviewView: null,
  setOverviewView: (overviewView) => set({ overviewView }),
  viewRequest: null,
  requestView: (view) => set((s) => ({ viewRequest: { view, nonce: (s.viewRequest?.nonce ?? 0) + 1 } })),
  analysis: { status: "idle" },
  setAnalysis: (analysis) => set({ analysis }),
  pointScale: 1,
  setPointScale: (pointScale) => set({ pointScale }),
  background: "light",
  setBackground: (background) => set({ background }),
  focusRequest: null,
  focusOn: (target) => set((s) => ({ focusRequest: { target, nonce: (s.focusRequest?.nonce ?? 0) + 1 } })),
  sceneOffset: null,
  setSceneOffset: (sceneOffset) => set({ sceneOffset }),
  homeView: null,
  setHomeView: (homeView) => set({ homeView }),
}));
