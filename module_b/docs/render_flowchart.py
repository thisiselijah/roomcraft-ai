#!/usr/bin/env python3
"""Render the Module B dual-path pipeline as a README PNG."""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


ROOT = Path(__file__).resolve().parent
OUTPUT = ROOT / "images" / "module_b_pipeline_flowchart.png"
FONT_REGULAR = "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc"
FONT_BOLD = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"

W, H = 1800, 2260
BG = "#f8fafc"
TEXT = "#0f172a"
MUTED = "#475569"
LINE = "#64748b"


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(FONT_BOLD if bold else FONT_REGULAR, size)


image = Image.new("RGB", (W, H), BG)
draw = ImageDraw.Draw(image)


def centered_text(box: tuple[int, int, int, int], text: str, size: int = 32,
                  color: str = TEXT, bold: bool = False, spacing: int = 8) -> None:
    x1, y1, x2, y2 = box
    fnt = font(size, bold)
    bounds = draw.multiline_textbbox((0, 0), text, font=fnt, spacing=spacing, align="center")
    tw, th = bounds[2] - bounds[0], bounds[3] - bounds[1]
    draw.multiline_text(
        ((x1 + x2 - tw) / 2, (y1 + y2 - th) / 2),
        text,
        font=fnt,
        fill=color,
        spacing=spacing,
        align="center",
    )


def node(box: tuple[int, int, int, int], text: str, fill: str, outline: str,
         size: int = 30, radius: int = 22, width: int = 4, bold: bool = False) -> None:
    draw.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)
    centered_text(box, text, size=size, bold=bold)


def diamond(center: tuple[int, int], half_width: int, half_height: int,
            text: str, fill: str, outline: str) -> None:
    cx, cy = center
    points = [(cx, cy - half_height), (cx + half_width, cy),
              (cx, cy + half_height), (cx - half_width, cy)]
    draw.polygon(points, fill=fill, outline=outline)
    draw.line(points + [points[0]], fill=outline, width=4, joint="curve")
    centered_text((cx - half_width, cy - half_height, cx + half_width, cy + half_height),
                  text, size=31, bold=True)


def arrow(start: tuple[int, int], end: tuple[int, int], color: str = LINE,
          width: int = 5) -> None:
    draw.line([start, end], fill=color, width=width)
    angle = math.atan2(end[1] - start[1], end[0] - start[0])
    head = 18
    spread = 0.55
    p1 = (end[0] - head * math.cos(angle - spread),
          end[1] - head * math.sin(angle - spread))
    p2 = (end[0] - head * math.cos(angle + spread),
          end[1] - head * math.sin(angle + spread))
    draw.polygon([end, p1, p2], fill=color)


def poly_arrow(points: list[tuple[int, int]], color: str = LINE, width: int = 5) -> None:
    for a, b in zip(points[:-2], points[1:-1]):
        draw.line([a, b], fill=color, width=width)
    arrow(points[-2], points[-1], color, width)


# Title
centered_text((100, 28, 1700, 100), "Module B：家具圖片轉點雲雙路線流程", 46, bold=True)
centered_text((150, 98, 1650, 145), "曲面家具使用 SF3D；方正家具使用硬表面參數化", 25, MUTED)

# Shared input
node((550, 175, 1250, 285), "使用者輸入家具圖片\nPNG／JPG／WebP", "#e2e8f0", "#475569", 31, bold=True)
arrow((900, 285), (900, 335))
node((550, 335, 1250, 435), "圖片檢查：格式、大小、家具數量", "#f1f5f9", "#64748b", 29)
arrow((900, 435), (900, 485))
diamond((900, 580), 300, 95, "判斷家具幾何類型", "#fef3c7", "#d97706")

# Branch connectors and labels
poly_arrow([(600, 580), (440, 580), (440, 690)], "#2563eb")
poly_arrow([(1200, 580), (1360, 580), (1360, 690)], "#ea580c")
centered_text((80, 590, 800, 665), "曲面／軟質／不規則\n玩偶、動物、軟墊椅", 24, "#1d4ed8", bold=True)
centered_text((1000, 590, 1720, 665), "平面／直角／硬式\n床、衣櫃、抽屜櫃", 24, "#c2410c", bold=True)

# Column headings
node((95, 690, 785, 785), "方法一：SF3D 重建", "#dbeafe", "#2563eb", 32, bold=True)
node((1015, 690, 1705, 785), "方法二：硬表面參數化", "#ffedd5", "#ea580c", 32, bold=True)

left_nodes = [
    "圖片去背、置中與正規化",
    "SF3D 推測完整三維表面",
    "生成帶材質的 GLB Mesh",
    "有尺寸：縮放成公尺\n無尺寸：保留 Normalized",
    "依三角形面積均勻取樣",
]
right_nodes = [
    "選擇床／衣櫃／抽屜櫃模板",
    "讀入實際尺寸或標記估計值",
    "建立長方體、門板、床架與抽屜",
    "強制平面、平行、垂直與 90°",
    "分配獨立 Object ID 並表面取樣",
]

y = 825
for index, (left_text, right_text) in enumerate(zip(left_nodes, right_nodes)):
    left_box = (95, y, 785, y + 105)
    right_box = (1015, y, 1705, y + 105)
    node(left_box, left_text, "#eff6ff", "#60a5fa", 26)
    node(right_box, right_text, "#fff7ed", "#fb923c", 26)
    if index < len(left_nodes) - 1:
        arrow((440, y + 105), (440, y + 135), "#3b82f6", 4)
        arrow((1360, y + 105), (1360, y + 135), "#f97316", 4)
    y += 135

# Merge
poly_arrow([(440, 1465), (440, 1510), (900, 1510), (900, 1560)], "#16a34a")
poly_arrow([(1360, 1465), (1360, 1510), (900, 1510), (900, 1560)], "#16a34a")
node((500, 1560, 1300, 1670), "統一輸出彩色 PLY", "#dcfce7", "#16a34a", 35, bold=True)
centered_text((430, 1672, 1370, 1720), "XYZ位置　／　Normal法向量　／　RGBA顏色　／　Object ID", 24, MUTED)

arrow((900, 1720), (900, 1770))
node((320, 1770, 1480, 1885),
     "輸出結果：完整 PLY、獨立物件 PLY、GLB、Metadata、Scene Manifest",
     "#f3e8ff", "#9333ea", 27)
arrow((900, 1885), (900, 1935))
node((500, 1935, 1300, 2040), "瀏覽器選取物件：平移／旋轉／縮放", "#ede9fe", "#7c3aed", 29)
arrow((900, 2040), (900, 2090))
node((410, 2090, 1390, 2195), "套用 4×4 Transform → 與 Module A 房間點雲合併", "#ccfbf1", "#0f766e", 29, bold=True)

OUTPUT.parent.mkdir(parents=True, exist_ok=True)
image.save(OUTPUT, optimize=True)
print(OUTPUT)
