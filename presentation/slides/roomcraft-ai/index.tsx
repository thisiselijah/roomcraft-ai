import {
  type DesignSystem,
  type Page,
  type SlideMeta,
  type SlideTransition,
  useIsActivePage,
  useSlidePageNumber,
} from '@open-slide/core';
import { type CSSProperties, type ReactNode, useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';

export const design: DesignSystem = {
  palette: { bg: '#f3f0e8', text: '#141414', accent: '#1d3bff' },
  fonts: {
    display: 'Fraunces, "Noto Serif TC", "Songti TC", serif',
    body: '"Noto Sans TC", "PingFang TC", "Microsoft JhengHei", system-ui, sans-serif',
  },
  typeScale: { hero: 160, body: 30 },
  radius: 4,
};

// Extra colors outside the DesignSystem shape.
const ink = {
  muted: '#6f6a5e',
  rule: '#d6d1c4',
  stone: '#b8b2a3',
  sand: '#e3dfd4',
  red: '#e8492f',
  white: '#ffffff',
};
const ACCENT = '#1d3bff'; // for SVG fills and arithmetic; matches palette.accent
const mono = 'ui-monospace, "SF Mono", Menlo, Consolas, monospace';
const display = 'var(--osd-font-display)';

// --- Webfonts + keyframes (module level, slide-keyed, create-or-update) ----------------------

const FONT_HREF =
  'https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,700;9..144,900&family=Noto+Serif+TC:wght@700;900&family=Noto+Sans+TC:wght@400;500;700&display=swap';
const FONT_LINK_ID = 'osd-webfont-roomcraft-ai';
const STYLE_ID = 'osd-styles-roomcraft-ai';
const css = `
@keyframes osdrc-dot { from { opacity: 0; transform: translate(var(--dx), var(--dy)); } }
@keyframes osdrc-rise { from { opacity: 0; transform: translateY(18px); } }
@keyframes osdrc-fade { from { opacity: 0; } }
@keyframes osdrc-wipe { from { clip-path: inset(0 100% 0 0); } }
@keyframes osdrc-pop { from { opacity: 0; transform: scale(0.2); } }
@keyframes osdrc-scan { from { transform: translateY(0); opacity: 1; } to { transform: translateY(600px); opacity: 0; } }
@media (prefers-reduced-motion: reduce) { .osdrc { animation: none !important; } }
`;
if (typeof document !== 'undefined') {
  let link = document.getElementById(FONT_LINK_ID) as HTMLLinkElement | null;
  if (!link) {
    link = document.createElement('link');
    link.id = FONT_LINK_ID;
    link.rel = 'stylesheet';
    document.head.appendChild(link);
  }
  if (link.href !== FONT_HREF) link.href = FONT_HREF;
  let style = document.getElementById(STYLE_ID);
  if (!style) {
    style = document.createElement('style');
    style.id = STYLE_ID;
    document.head.appendChild(style);
  }
  if (style.textContent !== css) style.textContent = css;
}

/** An entrance animation, only on the page the audience is watching; elsewhere the final state. */
const anim = (active: boolean, spec: string): CSSProperties => (active ? { animation: spec } : {});

/** A number that counts up once the page is shown. */
function useCount(target: number, active: boolean, ms: number, delay = 0) {
  const [value, setValue] = useState(active ? 0 : target);
  useEffect(() => {
    if (!active) {
      setValue(target);
      return;
    }
    let raf = 0;
    const t0 = performance.now() + delay;
    const tick = (t: number) => {
      const p = Math.min(1, Math.max(0, (t - t0) / ms));
      setValue(target * (1 - (1 - p) ** 3));
      if (p < 1) raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [active, target, ms, delay]);
  return value;
}

// --- Shared chrome ------------------------------------------------------------------------------

const fill: CSSProperties = {
  width: '100%',
  height: '100%',
  position: 'relative',
  background: 'var(--osd-bg)',
  color: 'var(--osd-text)',
  fontFamily: 'var(--osd-font-body)',
  overflow: 'hidden',
};

const PageNumber = () => {
  const { current, total } = useSlidePageNumber();
  return (
    <span>
      {String(current).padStart(2, '0')} / {String(total).padStart(2, '0')}
    </span>
  );
};

const Chrome = ({ section }: { section: string }) => (
  <>
    <div
      style={{
        position: 'absolute',
        top: 52,
        left: 120,
        right: 120,
        display: 'flex',
        justifyContent: 'space-between',
        fontFamily: mono,
        fontSize: 22,
        letterSpacing: '0.14em',
        color: ink.muted,
      }}
    >
      <span style={{ color: 'var(--osd-text)', fontWeight: 700 }}>ROOMCRAFT AI</span>
      <span>{section}</span>
    </div>
    <div style={{ position: 'absolute', top: 96, left: 120, right: 120, height: 1, background: ink.rule }} />
    <div
      style={{
        position: 'absolute',
        bottom: 48,
        left: 120,
        right: 120,
        display: 'flex',
        justifyContent: 'space-between',
        fontSize: 20,
        color: ink.muted,
      }}
    >
      <span>基於三維重建與空間理解語言模型之家具配置推薦系統</span>
      <span style={{ fontFamily: mono, fontSize: 22 }}>
        <PageNumber />
      </span>
    </div>
  </>
);

const Eyebrow = ({ children, top = 150 }: { children: ReactNode; top?: number }) => (
  <div
    style={{
      position: 'absolute',
      top,
      left: 120,
      display: 'flex',
      alignItems: 'center',
      gap: 18,
      fontFamily: mono,
      fontSize: 24,
      letterSpacing: '0.12em',
      color: 'var(--osd-accent)',
    }}
  >
    <span style={{ width: 48, height: 3, background: 'var(--osd-accent)' }} />
    {children}
  </div>
);

const Headline = ({ children, active, top = 196 }: { children: ReactNode; active: boolean; top?: number }) => (
  <h2
    className="osdrc"
    style={{
      position: 'absolute',
      top,
      left: 120,
      right: 120,
      margin: 0,
      fontFamily: display,
      fontSize: 68,
      fontWeight: 900,
      lineHeight: 1.2,
      letterSpacing: '-0.01em',
      ...anim(active, 'osdrc-rise .6s cubic-bezier(0,0,.2,1) .05s both'),
    }}
  >
    {children}
  </h2>
);

const Sub = ({ children, active, top = 292 }: { children: ReactNode; active: boolean; top?: number }) => (
  <p
    className="osdrc"
    style={{
      position: 'absolute',
      top,
      left: 120,
      right: 120,
      margin: 0,
      fontSize: 30,
      lineHeight: 1.5,
      color: ink.muted,
      ...anim(active, 'osdrc-rise .6s cubic-bezier(0,0,.2,1) .15s both'),
    }}
  >
    {children}
  </p>
);

const Swatch = ({ color, label, outline }: { color: string; label: string; outline?: boolean }) => (
  <span style={{ display: 'inline-flex', alignItems: 'center', gap: 12 }}>
    <span
      style={{
        width: 22,
        height: 22,
        background: outline ? 'transparent' : color,
        border: outline ? `2px solid ${color}` : 'none',
        boxSizing: 'border-box',
      }}
    />
    {label}
  </span>
);

// --- Cover: a room assembling from points ----------------------------------------------------

type Dot = { x: number; y: number; r: number; o: number; accent: boolean; d: number; dx: number; dy: number };

function mulberry32(seed: number) {
  let a = seed;
  return () => {
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

const ISO_K = 104; // px per metre
const iso = (x: number, y: number, z: number): [number, number] => [
  (x - y) * Math.cos(Math.PI / 6) * ISO_K,
  ((x + y) * 0.5 - z) * ISO_K,
];
// Room: 4 × 3.2 m, walls 2.4 m. Projected bounds, so the SVG can be offset to start at 0.
const ISO_X0 = -3.2 * Math.cos(Math.PI / 6) * ISO_K;
const ISO_Y0 = -2.4 * ISO_K;
const ISO_W = 7.2 * Math.cos(Math.PI / 6) * ISO_K;
const ISO_H = 6.0 * ISO_K;
const at = (x: number, y: number, z: number): [number, number] => {
  const [px, py] = iso(x, y, z);
  return [px - ISO_X0 + 8, py - ISO_Y0 + 8];
};

const DOTS: Dot[] = (() => {
  const R = mulberry32(7);
  const dots: Dot[] = [];
  const add = (
    n: number,
    surface: (u: number, v: number) => [number, number, number],
    kind: 'room' | 'furniture' | 'placed',
  ) => {
    for (let i = 0; i < n; i++) {
      const [x, y, z] = surface(R(), R());
      const [px, py] = at(x, y, z);
      const angle = R() * Math.PI * 2;
      const dist = 80 + R() * 220;
      if (kind === 'room') {
        dots.push({ x: px, y: py, r: 2.4, o: 0.25 + R() * 0.35, accent: false, d: 0.1 + (z / 2.4) * 0.4 + R() * 0.6,
          dx: Math.cos(angle) * dist, dy: Math.sin(angle) * dist });
      } else if (kind === 'furniture') {
        dots.push({ x: px, y: py, r: 2.8, o: 0.7 + R() * 0.3, accent: false, d: 1.0 + R() * 0.5,
          dx: Math.cos(angle) * 40, dy: Math.sin(angle) * 40 });
      } else {
        dots.push({ x: px, y: py, r: 3.2, o: 0.85 + R() * 0.15, accent: true, d: 1.8 + R() * 0.35,
          dx: 0, dy: -170 - R() * 60 });
      }
    }
  };
  // Room shell.
  add(420, (u, v) => [u * 4, v * 3.2, 0], 'room');
  add(260, (u, v) => [0, u * 3.2, v * 2.4], 'room');
  add(300, (u, v) => [u * 4, 0, v * 2.4], 'room');
  // Bed against the back wall, wardrobe in the corner.
  add(60, (u, v) => [0.3 + u * 1.8, v * 2.1, 0.55], 'furniture');
  add(35, (u, v) => [0.3 + u * 1.8, 2.1, v * 0.55], 'furniture');
  add(45, (u, v) => [2.1, u * 2.1, v * 0.55], 'furniture');
  add(30, (u, v) => [0.3 + u * 1.8, 0.04, 0.55 + v * 0.55], 'furniture');
  add(45, (u, v) => [0.65, 2.3 + u * 0.9, v * 2], 'furniture');
  add(25, (u, v) => [u * 0.65, 3.2, v * 2], 'furniture');
  add(15, (u, v) => [u * 0.65, 2.3 + v * 0.9, 2], 'furniture');
  // The newly placed desk.
  add(45, (u, v) => [2.9 + u * 0.8, v * 0.7, 0.75], 'placed');
  add(30, (u, v) => [3.7, u * 0.7, v * 0.75], 'placed');
  add(30, (u, v) => [2.9 + u * 0.8, 0.7, v * 0.75], 'placed');
  return dots;
})();

// Verification box around the desk (slightly padded).
const BOX = (() => {
  const [x0, x1, y0, y1, z0, z1] = [2.85, 3.75, -0.02, 0.75, 0, 0.8];
  const c = (x: number, y: number, z: number) => at(x, y, z);
  const corners = [
    c(x0, y0, z0), c(x1, y0, z0), c(x1, y1, z0), c(x0, y1, z0),
    c(x0, y0, z1), c(x1, y0, z1), c(x1, y1, z1), c(x0, y1, z1),
  ];
  const edges = [[0, 1], [1, 2], [2, 3], [3, 0], [4, 5], [5, 6], [6, 7], [7, 4], [0, 4], [1, 5], [2, 6], [3, 7]];
  return { corners, edges };
})();

// The room's edges: floor outline, wall corners and wall tops.
const ROOM_EDGES: [number, number, number, number, number, number][] = [
  [0, 0, 0, 4, 0, 0], [4, 0, 0, 4, 3.2, 0], [4, 3.2, 0, 0, 3.2, 0], [0, 3.2, 0, 0, 0, 0],
  [0, 0, 0, 0, 0, 2.4], [4, 0, 0, 4, 0, 2.4], [0, 3.2, 0, 0, 3.2, 2.4],
  [0, 0, 2.4, 4, 0, 2.4], [0, 0, 2.4, 0, 3.2, 2.4],
];

const PointRoom = ({ active }: { active: boolean }) => {
  const tag = BOX.corners[4];
  return (
    <svg width={ISO_W + 16} height={ISO_H + 16} viewBox={`0 0 ${ISO_W + 16} ${ISO_H + 16}`} style={{ overflow: 'visible' }}>
      {DOTS.map((p, i) => (
        <circle
          // biome-ignore lint/suspicious/noArrayIndexKey: generated, fixed point set
          key={i}
          className="osdrc"
          cx={p.x}
          cy={p.y}
          r={p.r}
          opacity={p.o}
          style={{
            fill: p.accent ? ACCENT : '#141414',
            ['--dx' as string]: `${p.dx}px`,
            ['--dy' as string]: `${p.dy}px`,
            ...anim(active, `osdrc-dot 1s cubic-bezier(.2,.7,.2,1) ${p.d}s both`),
          }}
        />
      ))}
      <g className="osdrc" style={anim(active, 'osdrc-fade .8s ease-out .9s both')}>
        {ROOM_EDGES.map(([x1, y1, z1, x2, y2, z2]) => {
          const [ax, ay] = at(x1, y1, z1);
          const [bx, by] = at(x2, y2, z2);
          return (
            <line
              key={`${x1}${y1}${z1}${x2}${y2}${z2}`}
              x1={ax}
              y1={ay}
              x2={bx}
              y2={by}
              stroke="#141414"
              strokeOpacity={0.35}
              strokeWidth={1.2}
            />
          );
        })}
      </g>
      <g className="osdrc" style={anim(active, 'osdrc-fade .5s ease-out 2.5s both')}>
        {BOX.edges.map(([a, b]) => (
          <line
            key={`${a}-${b}`}
            x1={BOX.corners[a][0]}
            y1={BOX.corners[a][1]}
            x2={BOX.corners[b][0]}
            y2={BOX.corners[b][1]}
            stroke={ACCENT}
            strokeWidth={1.6}
            strokeDasharray="6 5"
          />
        ))}
        <line x1={tag[0]} y1={tag[1]} x2={tag[0] - 40} y2={tag[1] - 110} stroke={ACCENT} strokeWidth={1.6} />
        <rect x={tag[0] - 290} y={tag[1] - 166} width={290} height={56} fill={ACCENT} />
        <text x={tag[0] - 272} y={tag[1] - 129} fill="#fff" fontFamily={mono} fontSize={22} letterSpacing="0.06em">
          ✓ 已通過幾何檢查
        </text>
      </g>
      {active && (
        <rect
          className="osdrc"
          x={0}
          y={0}
          width={ISO_W + 16}
          height={3}
          fill={ACCENT}
          opacity={0}
          style={{ animation: 'osdrc-scan 1.6s ease-in-out 2.4s 1 both' }}
        />
      )}
    </svg>
  );
};

const Cover: Page = () => {
  const active = useIsActivePage();
  const rise = (delay: number) => anim(active, `osdrc-rise .7s cubic-bezier(0,0,.2,1) ${delay}s both`);
  return (
    <div style={fill}>
      <div
        style={{
          position: 'absolute',
          top: 52,
          left: 120,
          right: 120,
          display: 'flex',
          justifyContent: 'space-between',
          fontFamily: mono,
          fontSize: 22,
          letterSpacing: '0.14em',
          color: ink.muted,
        }}
      >
        <span style={{ color: 'var(--osd-text)', fontWeight: 700 }}>ROOMCRAFT AI</span>
        <span>PROJECT REPORT · 2026</span>
      </div>
      <div style={{ position: 'absolute', top: 96, left: 120, right: 120, height: 1, background: ink.rule }} />

      <div style={{ position: 'absolute', top: 118, left: 1124 }}>
        <PointRoom active={active} />
      </div>

      <div
        className="osdrc"
        style={{
          position: 'absolute',
          top: 170,
          left: 120,
          fontFamily: mono,
          fontSize: 24,
          letterSpacing: '0.12em',
          color: 'var(--osd-accent)',
          display: 'flex',
          alignItems: 'center',
          gap: 18,
          ...rise(0.1),
        }}
      >
        <span style={{ width: 48, height: 3, background: 'var(--osd-accent)' }} />
        3D RECONSTRUCTION × SPATIAL LANGUAGE MODEL
      </div>
      <p
        className="osdrc"
        style={{
          position: 'absolute',
          top: 232,
          left: 120,
          width: 900,
          margin: 0,
          fontFamily: '"Noto Serif TC", "Songti TC", serif',
          fontWeight: 700,
          fontSize: 52,
          lineHeight: 1.35,
          ...rise(0.25),
        }}
      >
        拍一段影片、說一句中文，
        <br />
        家具就放進你的房間。
      </p>
      <p
        className="osdrc"
        style={{
          position: 'absolute',
          top: 420,
          left: 120,
          width: 860,
          margin: 0,
          fontSize: 30,
          lineHeight: 1.6,
          color: ink.muted,
          ...rise(0.4),
        }}
      >
        手機影片重建公尺尺度點雲，語言模型理解指令，幾何檢查確保每一件都放得下、站得穩。
      </p>

      <div
        className="osdrc"
        style={{
          position: 'absolute',
          top: 676,
          left: 120,
          fontFamily: '"Noto Serif TC", "Songti TC", serif',
          fontWeight: 700,
          fontSize: 48,
          lineHeight: 1.2,
          ...rise(0.55),
        }}
      >
        基於三維重建與空間理解語言模型之
      </div>
      <h1
        className="osdrc"
        style={{
          position: 'absolute',
          top: 744,
          left: 112,
          margin: 0,
          fontFamily: '"Noto Serif TC", "Songti TC", serif',
          fontWeight: 900,
          fontSize: 'var(--osd-size-hero)',
          lineHeight: 1.05,
          letterSpacing: '-0.02em',
          ...rise(0.7),
        }}
      >
        家具配置推薦<span style={{ color: 'var(--osd-accent)' }}>系統</span>
      </h1>

      <div style={{ position: 'absolute', top: 960, left: 120, right: 120, height: 1, background: ink.rule }} />
      <div
        style={{
          position: 'absolute',
          top: 984,
          left: 120,
          right: 120,
          display: 'flex',
          justifyContent: 'space-between',
          fontFamily: mono,
          fontSize: 22,
          letterSpacing: '0.06em',
          color: ink.muted,
        }}
      >
        <span>影片 → 房間點雲 → 中文指令 → 驗證過的擺放</span>
        <PageNumber />
      </div>
    </div>
  );
};

// --- Results 01: with vs without the geometry check -------------------------------------------

const Meter = ({ value, color, active, delay }: { value: number; color: string; active: boolean; delay: number }) => (
  <div style={{ width: 760, height: 14, background: ink.sand }}>
    <div
      className="osdrc"
      style={{
        width: `${value}%`,
        height: '100%',
        background: color,
        ...anim(active, `osdrc-wipe 1.1s cubic-bezier(.2,.7,.2,1) ${delay}s both`),
      }}
    />
  </div>
);

const Contrast = ({
  left,
  label,
  pct,
  color,
  frac,
  collision,
  collisionFrac,
  active,
  delay,
}: {
  left: number;
  label: string;
  pct: number;
  color: string;
  frac: string;
  collision: number;
  collisionFrac: string;
  active: boolean;
  delay: number;
}) => {
  const n = useCount(pct, active, 1300, delay * 1000);
  return (
    <div style={{ position: 'absolute', top: 372, left, width: 760 }}>
      <div style={{ fontFamily: mono, fontSize: 24, letterSpacing: '0.08em', color: ink.muted }}>{label}</div>
      <div
        style={{
          fontFamily: 'Fraunces, serif',
          fontWeight: 900,
          fontSize: 240,
          lineHeight: 0.95,
          letterSpacing: '-0.04em',
          color,
          marginTop: 12,
          fontVariantNumeric: 'tabular-nums',
        }}
      >
        {Math.round(n)}%
      </div>
      <div style={{ fontSize: 30, marginTop: 12, marginBottom: 20 }}>
        一次就能用 <span style={{ fontFamily: mono, color: ink.muted }}>{frac}</span>
      </div>
      <Meter value={pct} color={color} active={active} delay={delay} />
      <div style={{ fontSize: 28, marginTop: 40, marginBottom: 16, display: 'flex', justifyContent: 'space-between' }}>
        <span>碰撞（有放的之中）</span>
        <span style={{ fontFamily: mono, color: collision > 50 ? ink.red : ink.muted }}>
          {collision}% · {collisionFrac}
        </span>
      </div>
      <Meter value={collision} color={ink.red} active={active} delay={delay + 0.4} />
    </div>
  );
};

const ResultsCheck: Page = () => {
  const active = useIsActivePage();
  return (
    <div style={fill}>
      <Chrome section="實驗結果 · 01" />
      <Eyebrow>實驗結果 ── 有沒有幾何檢查</Eyebrow>
      <Headline active={active}>
        幾何檢查，讓可用率從 5% 到 <span style={{ color: 'var(--osd-accent)' }}>84%</span>
      </Headline>
      <Contrast
        left={120}
        label="完整系統"
        pct={84}
        color={ACCENT}
        frac="93 / 111"
        collision={3}
        collisionFrac="3 / 98"
        active={active}
        delay={0.3}
      />
      <div style={{ position: 'absolute', top: 372, left: 959, width: 1, height: 470, background: ink.rule }} />
      <Contrast
        left={1040}
        label="關掉幾何檢查 · 語言模型直接給座標"
        pct={5}
        color="#141414"
        frac="5 / 111"
        collision={95}
        collisionFrac="99 / 104"
        active={active}
        delay={0.6}
      />
      <p
        style={{
          position: 'absolute',
          top: 892,
          left: 120,
          right: 120,
          margin: 0,
          fontSize: 22,
          lineHeight: 1.5,
          color: ink.muted,
        }}
      >
        42 句中文指令（37 句做得到）× 3 輪，同一間臥室；兩組語言理解相同，由另外寫的評分程式以掃描點雲判定。
      </p>
    </div>
  );
};

// --- Results 02: ablation ---------------------------------------------------------------------

const PX_PER_TASK = 1100 / 80;

const Segment = ({ n, color, text }: { n: number; color: string; text: string }) => (
  <div
    style={{
      width: n * PX_PER_TASK,
      height: '100%',
      background: color,
      color: text,
      display: 'flex',
      alignItems: 'center',
      justifyContent: 'center',
      fontFamily: mono,
      fontSize: 24,
      fontWeight: 700,
      boxShadow: `inset -2px 0 0 ${'var(--osd-bg)'}`,
    }}
  >
    {n * PX_PER_TASK >= 40 ? n : ''}
  </div>
);

const BarRow = ({
  label,
  ok,
  bad,
  none,
  index,
  active,
  emphasis,
}: {
  label: string;
  ok: number;
  bad: number;
  none: number;
  index: number;
  active: boolean;
  emphasis?: string;
}) => {
  const delay = 0.35 + index * 0.14;
  const pct = useCount((ok / 80) * 100, active, 900, delay * 1000);
  return (
    <div style={{ display: 'flex', alignItems: 'center', height: 58, gap: 32 }}>
      <div
        style={{
          width: 300,
          textAlign: 'right',
          fontSize: 28,
          fontWeight: emphasis ? 700 : 400,
          color: emphasis ? 'var(--osd-text)' : ink.muted,
        }}
      >
        {label}
      </div>
      <div
        className="osdrc"
        style={{
          width: 1100,
          height: 58,
          display: 'flex',
          ...anim(active, `osdrc-wipe .9s cubic-bezier(.2,.7,.2,1) ${delay}s both`),
        }}
      >
        <Segment n={ok} color={ACCENT} text={ink.white} />
        <Segment n={bad} color={ink.stone} text="#141414" />
        <Segment n={none} color={ink.sand} text={ink.muted} />
      </div>
      <div style={{ width: 190, display: 'flex', alignItems: 'baseline', gap: 10 }}>
        <span
          style={{
            fontFamily: 'Fraunces, serif',
            fontWeight: 900,
            fontSize: 44,
            fontVariantNumeric: 'tabular-nums',
            color: emphasis ?? 'var(--osd-text)',
          }}
        >
          {Math.round(pct)}%
        </span>
        <span style={{ fontSize: 22, color: ink.muted }}>成功</span>
      </div>
    </div>
  );
};

const ResultsAblation: Page = () => {
  const active = useIsActivePage();
  return (
    <div style={fill}>
      <Chrome section="實驗結果 · 02" />
      <Eyebrow>實驗結果 ── 消融實驗</Eyebrow>
      <Headline active={active}>掃描點與支撐檢查，貢獻最大</Headline>
      <Sub active={active}>80 題可行任務；搜尋方法、語言模型、題目都相同，只改變開啟的檢查，並直接給正確的指令意思。</Sub>
      <div
        style={{
          position: 'absolute',
          top: 372,
          left: 452,
          display: 'flex',
          gap: 44,
          fontSize: 24,
          color: ink.muted,
        }}
      >
        <Swatch color={ACCENT} label="成功" />
        <Swatch color={ink.stone} label="放了，但位置不合格" />
        <Swatch color={ink.sand} label="沒有放" />
      </div>
      <div
        style={{
          position: 'absolute',
          top: 424,
          left: 120,
          display: 'flex',
          flexDirection: 'column',
          gap: 16,
        }}
      >
        <BarRow label="完整檢查" ok={49} bad={3} none={28} index={0} active={active} emphasis={ACCENT} />
        <BarRow label="關閉家具外框" ok={49} bad={3} none={28} index={1} active={active} />
        <BarRow label="關閉牆壁" ok={48} bad={4} none={28} index={2} active={active} />
        <BarRow label="關閉支撐與重心" ok={42} bad={19} none={19} index={3} active={active} />
        <BarRow label="關閉掃描點" ok={36} bad={20} none={24} index={4} active={active} />
        <BarRow label="四項全部關閉" ok={9} bad={60} none={11} index={5} active={active} emphasis={ink.red} />
      </div>
      <p
        style={{
          position: 'absolute',
          top: 902,
          left: 120,
          right: 120,
          margin: 0,
          fontSize: 22,
          color: ink.muted,
        }}
      >
        隨機測試集 100 題，另外 20 題本來就放不下，不在圖中。同一間臥室，各條件執行 1 次，由另外寫的評分程式判定。
      </p>
    </div>
  );
};

// --- Results 03: six in a row -----------------------------------------------------------------

// Rows: the 1st…6th piece; columns: 20 random orders. o placed well, r refused, x placed wrong.
const SYSTEM_GRID = [
  'oooooorooorrooorooox',
  'rooooroooooorooooooo',
  'xoroorooorooorroooro',
  'orooxooooroooooooroo',
  'rorrooorroooorororoo',
  'ooooroorooooooooroor',
];
const MODEL_GRID = [
  'xxxxxxxxxxxxxxxxxxxx',
  'xxxxxxxxxxxxxxxxxxox',
  'xxxxxxxxxxxxxxxxxxxx',
  'xxxxxxxxxxxxxxxxxxxx',
  'xxxxxxxxxxxxxxxxxxxx',
  'xxxxxxxxxxxxxxxxxxxx',
];
const CELL = 30;
const GAP = 6;

const Grid = ({ rows, active, start }: { rows: string[]; active: boolean; start: number }) => (
  <div
    style={{
      display: 'grid',
      gridTemplateColumns: `repeat(20, ${CELL}px)`,
      gridAutoRows: CELL,
      gap: GAP,
    }}
  >
    {rows.flatMap((row, r) =>
      row.split('').map((c, col) => (
        <div
          // biome-ignore lint/suspicious/noArrayIndexKey: fixed result grid
          key={`${r}-${col}`}
          className="osdrc"
          style={{
            background: c === 'o' ? ACCENT : c === 'x' ? ink.red : 'transparent',
            border: c === 'r' ? `2px solid ${ink.stone}` : 'none',
            boxSizing: 'border-box',
            ...anim(active, `osdrc-pop .35s cubic-bezier(.2,.7,.2,1) ${start + (col * 6 + r) * 0.011}s both`),
          }}
        />
      )),
    )}
  </div>
);

const FillResult = ({
  top,
  label,
  rows,
  count,
  color,
  detail,
  active,
  start,
}: {
  top: number;
  label: string;
  rows: string[];
  count: number;
  color: string;
  detail: string;
  active: boolean;
  start: number;
}) => {
  const n = useCount(count, active, 1300, start * 1000);
  return (
    <div style={{ position: 'absolute', top, left: 120, right: 120, height: 250 }}>
      <div style={{ fontFamily: mono, fontSize: 24, letterSpacing: '0.08em', color: ink.muted, marginBottom: 14 }}>
        {label}
      </div>
      <Grid rows={rows} active={active} start={start} />
      <div style={{ position: 'absolute', top: 64, left: 920 }}>
        <div style={{ display: 'flex', alignItems: 'baseline', gap: 20 }}>
          <span
            style={{
              fontFamily: 'Fraunces, serif',
              fontWeight: 900,
              fontSize: 168,
              lineHeight: 1,
              letterSpacing: '-0.04em',
              color,
              fontVariantNumeric: 'tabular-nums',
            }}
          >
            {Math.round(n)}
          </span>
          <span style={{ fontFamily: mono, fontSize: 36, color: ink.muted }}>/ 120 擺好</span>
        </div>
        <div style={{ fontSize: 28, color: ink.muted, marginTop: 12 }}>{detail}</div>
      </div>
    </div>
  );
};

const ResultsFill: Page = () => {
  const active = useIsActivePage();
  return (
    <div style={fill}>
      <Chrome section="實驗結果 · 03" />
      <Eyebrow>實驗結果 ── 連續放 6 件</Eyebrow>
      <Headline active={active}>房間越來越滿，仍然放得對</Headline>
      <Sub active={active}>20 組隨機順序，每組連放 6 件，前面放的留在房間裡。每欄一組，由上而下是第 1–6 件。</Sub>
      <div
        style={{
          position: 'absolute',
          top: 372,
          left: 1040,
          display: 'flex',
          gap: 40,
          fontSize: 24,
          color: ink.muted,
        }}
      >
        <Swatch color={ACCENT} label="擺好" />
        <Swatch color={ink.stone} label="拒絕" outline />
        <Swatch color={ink.red} label="擺錯" />
      </div>
      <FillResult
        top={372}
        label="完整系統"
        rows={SYSTEM_GRID}
        count={89}
        color={ACCENT}
        detail="28 次拒絕（5 次確實沒位置）、3 次擺錯"
        active={active}
        start={0.4}
      />
      <FillResult
        top={650}
        label="對照組 · 語言模型直接決定位置"
        rows={MODEL_GRID}
        count={1}
        color="#141414"
        detail="其餘 119 次全部碰撞"
        active={active}
        start={1.9}
      />
    </div>
  );
};

// --- Pipeline timing ------------------------------------------------------------------------------
// One clock drives the whole chart: playhead, bars, labels and the counter all read the same eased
// time each frame, so they move as one. Only transform/opacity change (GPU-composited), written
// straight to the DOM from requestAnimationFrame instead of re-rendering React every frame.

const TOTAL_S = 162.4;
const SWEEP_MS = 3600;
const SWEEP_DELAY_MS = 350;
const LABEL_FADE_S = 5; // simulated seconds for a value label to fade in after its bar ends
const PX_PER_S = 1180 / 180;
const tone = { room: '#141414', photo: '#8a8574', talk: ACCENT, render: '#c9c3b3' };
const easeInOutSine = (p: number) => -(Math.cos(Math.PI * p) - 1) / 2;

type TimeRowEls = { bar: HTMLDivElement | null; label: HTMLDivElement | null; start: number; len: number };
type Register = (index: number, els: TimeRowEls) => void;

const TimeRow = ({
  index,
  register,
  label,
  start,
  len,
  color,
  value,
}: {
  index: number;
  register: Register;
  label: string;
  start: number;
  len: number;
  color: string;
  value: string;
}) => {
  const els: TimeRowEls = { bar: null, label: null, start, len };
  return (
    <div style={{ display: 'flex', alignItems: 'center', height: 42, gap: 32 }}>
      <div style={{ width: 380, textAlign: 'right', fontSize: 26, color: ink.muted }}>{label}</div>
      <div style={{ position: 'relative', width: 1180, height: 42 }}>
        <div
          ref={(el) => {
            els.bar = el;
            register(index, els);
          }}
          style={{
            position: 'absolute',
            left: start * PX_PER_S,
            width: Math.max(len * PX_PER_S, 5),
            height: 42,
            background: color,
            transformOrigin: 'left center',
            willChange: 'transform',
          }}
        />
        <div
          ref={(el) => {
            els.label = el;
            register(index, els);
          }}
          style={{
            position: 'absolute',
            left: (start + len) * PX_PER_S + 8,
            top: 0,
            height: 42,
            padding: '0 6px',
            background: 'var(--osd-bg)',
            display: 'flex',
            alignItems: 'center',
            fontFamily: mono,
            fontSize: 24,
            whiteSpace: 'nowrap',
            color: color === ACCENT ? ACCENT : 'var(--osd-text)',
            fontWeight: color === ACCENT ? 700 : 400,
            willChange: 'opacity, transform',
          }}
        >
          {value}
        </div>
      </div>
    </div>
  );
};

const Tick = ({ s }: { s: number }) => (
  <div style={{ position: 'absolute', left: s * PX_PER_S, top: 0, bottom: 0 }}>
    <div style={{ position: 'absolute', top: 0, bottom: 36, width: 1, background: ink.rule }} />
    <div
      style={{
        position: 'absolute',
        bottom: 0,
        transform: 'translateX(-50%)',
        fontFamily: mono,
        fontSize: 22,
        color: ink.muted,
      }}
    >
      {s}
    </div>
  </div>
);

const Timing: Page = () => {
  const active = useIsActivePage();
  const rows = useRef<TimeRowEls[]>([]);
  const playhead = useRef<HTMLDivElement>(null);
  const counter = useRef<HTMLSpanElement>(null);
  const register = useCallback<Register>((index, els) => {
    rows.current[index] = els;
  }, []);

  // Draw the chart as it is `s` simulated seconds in.
  const draw = useCallback((s: number) => {
    if (playhead.current) playhead.current.style.transform = `translateX(${s * PX_PER_S}px)`;
    if (counter.current) counter.current.textContent = s.toFixed(1);
    for (const row of rows.current) {
      if (!row) continue;
      const grown = Math.min(1, Math.max(0, (s - row.start) / row.len));
      const shown = Math.min(1, Math.max(0, (s - row.start - row.len) / LABEL_FADE_S));
      if (row.bar) row.bar.style.transform = `scaleX(${grown})`;
      if (row.label) {
        row.label.style.opacity = String(s >= TOTAL_S ? 1 : shown);
        row.label.style.transform = `translateX(${(1 - shown) * -10}px)`;
      }
    }
  }, []);

  // Before paint: start from zero when shown, otherwise the finished chart.
  useLayoutEffect(() => {
    const reduce = typeof matchMedia !== 'undefined' && matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (!active || reduce) {
      draw(TOTAL_S);
      return;
    }
    draw(0);
    let raf = 0;
    const t0 = performance.now() + SWEEP_DELAY_MS;
    const tick = (now: number) => {
      const p = Math.min(1, Math.max(0, (now - t0) / SWEEP_MS));
      draw(easeInOutSine(p) * TOTAL_S);
      if (p < 1) raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => {
      cancelAnimationFrame(raf);
      draw(TOTAL_S);
    };
  }, [active, draw]);

  return (
    <div style={fill}>
      <Chrome section="流程時間" />
      <Eyebrow>流程時間 ── 依序執行、取最壞值</Eyebrow>
      <Headline active={active}>從一段影片到渲染完成：162 秒</Headline>
      <Sub active={active}>放一件家具只要 0.5–1 秒；最花時間的是照片轉 3D。</Sub>
      <div
        style={{
          position: 'absolute',
          top: 372,
          left: 532,
          right: 120,
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'center',
          fontSize: 24,
          color: ink.muted,
        }}
      >
        <div style={{ display: 'flex', gap: 36 }}>
          <Swatch color={tone.room} label="房間理解" />
          <Swatch color={tone.photo} label="照片轉 3D" />
          <Swatch color={tone.talk} label="互動" />
          <Swatch color={tone.render} label="渲染" />
        </div>
        <span style={{ fontFamily: mono, fontSize: 26, color: 'var(--osd-text)' }}>
          經過{' '}
          <span ref={counter} style={{ fontVariantNumeric: 'tabular-nums', display: 'inline-block', minWidth: 72, textAlign: 'right' }}>
            {TOTAL_S.toFixed(1)}
          </span>{' '}
          s
        </span>
      </div>
      {/* Grid lines + axis */}
      <div style={{ position: 'absolute', top: 428, left: 532, width: 1180, height: 500 }}>
        <Tick s={0} />
        <Tick s={20} />
        <Tick s={40} />
        <Tick s={60} />
        <Tick s={80} />
        <Tick s={100} />
        <Tick s={120} />
        <Tick s={140} />
        <Tick s={160} />
        <Tick s={180} />
        <div
          ref={playhead}
          style={{
            position: 'absolute',
            top: -8,
            bottom: 36,
            left: -1,
            width: 3,
            background: ACCENT,
            transform: `translateX(${TOTAL_S * PX_PER_S}px)`,
            willChange: 'transform',
          }}
        />
      </div>
      <div
        style={{
          position: 'absolute',
          top: 440,
          left: 120,
          display: 'flex',
          flexDirection: 'column',
          gap: 12,
        }}
      >
        <TimeRow index={0} register={register} label="1 房間重建（影片→點雲）" start={0} len={46} color={tone.room} value="46.0 s" />
        <TimeRow index={1} register={register} label="2 房間辨識（SpatialLM）" start={46} len={13.2} color={tone.room} value="13.2 s" />
        <TimeRow index={2} register={register} label="3a SF3D（狗）" start={59.2} len={13.7} color={tone.photo} value="13.7 s" />
        <TimeRow index={3} register={register} label="3b 模板（衣櫃）" start={72.9} len={1} color={tone.photo} value="1.0 s" />
        <TimeRow index={4} register={register} label="3c 多物件（1 桌 4 椅）" start={73.9} len={63.3} color={tone.photo} value="63.3 s" />
        <TimeRow index={5} register={register} label="4 聊天首句（GPU 後）" start={137.2} len={4.8} color={tone.talk} value="4.8 s（平時 0.7 s）" />
        <TimeRow index={6} register={register} label="5 放一件家具" start={142} len={1} color={tone.talk} value="0.5–1.0 s" />
        <TimeRow index={7} register={register} label="6 Blender 渲染（兩張）" start={143} len={19.4} color={tone.render} value="19.4 s" />
      </div>
      <div
        style={{
          position: 'absolute',
          top: 940,
          left: 532,
          fontSize: 22,
          color: ink.muted,
        }}
      >
        經過時間（秒）
      </div>
    </div>
  );
};

// --- Privacy --------------------------------------------------------------------------------------

const Pillar = ({
  num,
  title,
  body,
  active,
  delay,
}: {
  num: string;
  title: string;
  body: string;
  active: boolean;
  delay: number;
}) => (
  <div
    className="osdrc"
    style={{
      borderTop: '3px solid var(--osd-text)',
      paddingTop: 28,
      ...anim(active, `osdrc-rise .6s cubic-bezier(0,0,.2,1) ${delay}s both`),
    }}
  >
    <div
      style={{
        fontFamily: 'Fraunces, serif',
        fontWeight: 900,
        fontSize: 96,
        lineHeight: 1,
        color: 'var(--osd-accent)',
        letterSpacing: '-0.03em',
      }}
    >
      {num}
    </div>
    <div
      style={{
        fontFamily: '"Noto Serif TC", "Songti TC", serif',
        fontWeight: 900,
        fontSize: 40,
        lineHeight: 1.25,
        marginTop: 24,
      }}
    >
      {title}
    </div>
    <p style={{ fontSize: 28, lineHeight: 1.6, color: ink.muted, margin: '20px 0 0' }}>{body}</p>
  </div>
);

const Privacy: Page = () => {
  const active = useIsActivePage();
  return (
    <div style={fill}>
      <Chrome section="隱私與資料安全" />
      <Eyebrow>隱私與資料安全</Eyebrow>
      <Headline active={active}>
        你的房間，<span style={{ color: 'var(--osd-accent)' }}>只借不留</span>
      </Headline>
      <div
        style={{
          position: 'absolute',
          top: 372,
          left: 120,
          right: 120,
          display: 'grid',
          gridTemplateColumns: 'repeat(3, 1fr)',
          gap: 64,
        }}
      >
        <Pillar
          num="01"
          title="房間存在你的瀏覽器"
          body="掃描好的點雲存在瀏覽器裡；結果取回後伺服器就刪除，也沒有能列出別人資料的清單。"
          active={active}
          delay={0.2}
        />
        <Pillar
          num="02"
          title="只留需要的，用完即忘"
          body="辨識後只保留點的位置、抹掉顏色；閒置 30 分鐘自動刪除，服務重啟即清空。"
          active={active}
          delay={0.32}
        />
        <Pillar
          num="03"
          title="不經過第三方"
          body="VGGT、SpatialLM、SF3D 與語言模型都在自架主機上執行，資料不送外部服務。"
          active={active}
          delay={0.44}
        />
      </div>
      <div
        style={{
          position: 'absolute',
          top: 892,
          left: 120,
          right: 120,
          display: 'flex',
          alignItems: 'center',
          gap: 16,
          fontFamily: mono,
          fontSize: 22,
          color: ink.muted,
        }}
      >
        <span style={{ color: 'var(--osd-accent)' }}>✓</span>
        這些行為由自動化測試把關：module_c/service/test_privacy.py
      </div>
    </div>
  );
};

// --- Auto-play loop -------------------------------------------------------------------------------
// open-slide has no timed auto-advance, so the deck drives itself: every AUTO_S seconds it presses
// "next", and after the last step of the last page it goes back to the
// first page and keeps looping. Use it in Present mode (F): press R to start or stop, or open the
// deck with ?autoplay=8 (seconds per step) to start right away. A key you press yourself restarts
// the countdown, so you can still step through by hand.

const AUTO_DEFAULT_S = 6;
const AUTO_GLOBAL = '__osdrcAutoplay';

if (typeof window !== 'undefined') {
  type Auto = { dispose: () => void };
  const w = window as unknown as Record<string, Auto | undefined>;
  w[AUTO_GLOBAL]?.dispose(); // hot reload: drop the previous instance

  const onDeck = () => /\/s\/roomcraft-ai\/?$/.test(location.pathname);
  const fromUrl = Number(new URLSearchParams(location.search).get('autoplay'));
  const seconds = Math.min(Math.max(fromUrl > 0 ? fromUrl : AUTO_DEFAULT_S, 2), 120);
  let timer = 0;
  let badge: HTMLDivElement | null = null;
  let badgeTimer = 0;

  const press = (key: string) => window.dispatchEvent(new KeyboardEvent('keydown', { key, bubbles: true }));
  const where = () => `${location.search}|${document.querySelectorAll('[data-osd-step="pending"]').length}`;

  const show = (text: string) => {
    badge?.remove();
    badge = document.createElement('div');
    badge.textContent = text;
    Object.assign(badge.style, {
      position: 'fixed', left: '24px', bottom: '24px', zIndex: '2147483647', padding: '10px 16px',
      background: 'rgba(20,20,20,.82)', color: '#fff', font: '500 15px/1.2 system-ui, sans-serif',
      borderRadius: '999px', pointerEvents: 'none', transition: 'opacity .4s', opacity: '1',
    });
    (document.fullscreenElement ?? document.body).appendChild(badge);
    clearTimeout(badgeTimer);
    badgeTimer = window.setTimeout(() => {
      if (badge) badge.style.opacity = '0';
    }, 2200);
  };

  const schedule = () => {
    clearTimeout(timer);
    timer = window.setTimeout(step, seconds * 1000);
  };
  const step = () => {
    if (!onDeck()) return stop(false);
    const before = where();
    press('ArrowRight');
    // Nothing moved: this was the last step of the last page, so start over.
    window.setTimeout(() => {
      if (!running()) return;
      if (where() === before) press('Home');
      schedule();
    }, 150);
  };
  const running = () => timer !== 0;
  const start = () => {
    schedule();
    show(`⟳ 自動循環播放 · 每 ${seconds} 秒 · 按 R 停止`);
  };
  const stop = (announce = true) => {
    clearTimeout(timer);
    timer = 0;
    if (announce) show('■ 已停止自動播放');
  };

  const onKey = (e: KeyboardEvent) => {
    if (!e.isTrusted || !onDeck()) return; // ignore the presses made here
    const t = e.target as HTMLElement | null;
    if (t?.isContentEditable || t?.tagName === 'INPUT' || t?.tagName === 'TEXTAREA') return;
    if ((e.key === 'r' || e.key === 'R') && !e.metaKey && !e.ctrlKey && !e.altKey) {
      if (running()) stop();
      else start();
    } else if (running()) {
      schedule(); // a manual key restarts the countdown
    }
  };
  window.addEventListener('keydown', onKey);
  // The module can be evaluated more than once; only the live instance may start.
  const boot = fromUrl > 0 && onDeck() ? window.setTimeout(start, 1500) : 0;

  w[AUTO_GLOBAL] = {
    dispose: () => {
      window.removeEventListener('keydown', onKey);
      clearTimeout(boot);
      clearTimeout(timer);
      timer = 0;
      clearTimeout(badgeTimer);
      badge?.remove();
    },
  };
}

// --- Transitions ----------------------------------------------------------------------------------

const EASE_OUT = 'cubic-bezier(0, 0, 0.2, 1)';
const EASE_IN = 'cubic-bezier(0.4, 0, 1, 1)';
const HOLD: Keyframe[] = [{ opacity: 1 }, { opacity: 1 }];

export const transition: SlideTransition = {
  duration: 260,
  exit: { duration: 260, easing: EASE_IN, keyframes: HOLD },
  enter: {
    duration: 260,
    easing: EASE_OUT,
    keyframes: [
      { opacity: 0, transform: 'translateY(6px)' },
      { opacity: 1, transform: 'translateY(0)' },
    ],
  },
};

Cover.transition = {
  duration: 280,
  exit: { duration: 280, easing: EASE_IN, keyframes: HOLD },
  enter: {
    duration: 280,
    easing: EASE_OUT,
    keyframes: [
      { opacity: 0, transform: 'translateY(12px)', filter: 'blur(4px)' },
      { opacity: 1, transform: 'translateY(0)', filter: 'blur(0)' },
    ],
  },
};

export const meta: SlideMeta = {
  title: '基於三維重建與空間理解語言模型之家具配置推薦系統',
  createdAt: '2026-12-18T15:12:42.923Z',
};

export default [Cover, ResultsCheck, ResultsAblation, ResultsFill, Timing, Privacy] satisfies Page[];
