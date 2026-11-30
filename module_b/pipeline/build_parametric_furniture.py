#!/usr/bin/env python3
"""Unified hard-surface entry point for supported parametric furniture types."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, UnidentifiedImageError

from parametric_furniture_templates import TEMPLATE_BUILDERS, export_template


PROJECT_DIR = Path(__file__).resolve().parent
TEMPLATE_SCRIPTS = {
    "bed": PROJECT_DIR / "build_parametric_bed.py",
    "wardrobe": PROJECT_DIR / "build_parametric_wardrobe.py",
    "shelf": PROJECT_DIR / "build_parametric_shelf.py",
}
SUPPORTED_TYPES = (*TEMPLATE_SCRIPTS, *TEMPLATE_BUILDERS)


@dataclass(frozen=True)
class Classification:
    furniture_type: str
    method: str
    confidence: float
    measurements: dict[str, float]
    explanation: str


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Build a metric hard-surface furniture model through one command. "
            "Supported templates: bed, wardrobe, shelf."
        )
    )
    parser.add_argument("image", type=Path, help="Reference product image")
    parser.add_argument(
        "--type",
        choices=("auto", *SUPPORTED_TYPES),
        default="auto",
        help="Furniture template (default: heuristic auto selection)",
    )
    parser.add_argument(
        "--dimensions-m",
        type=float,
        nargs=3,
        required=True,
        metavar=("WIDTH", "HEIGHT", "DEPTH_OR_LENGTH"),
        help="Overall real dimensions in metres",
    )
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument(
        "--mattress-dimensions-m",
        type=float,
        nargs=3,
        metavar=("WIDTH", "THICKNESS", "LENGTH"),
        help="Optional bed mattress dimensions; inferred when omitted",
    )
    parser.add_argument(
        "--drawer-open-m",
        type=float,
        default=0.35,
        help="Bed drawer opening distance in metres (default: 0.35)",
    )
    parser.add_argument(
        "--points",
        type=int,
        help="Approximate total point budget; template defaults are used when omitted",
    )
    parser.add_argument(
        "--shelf-count", type=int, default=4,
        help="Shelf count for bookshelf/open-shelf/cabinet templates (default: 4)",
    )
    parser.add_argument(
        "--drawer-count", type=int, default=3,
        help="Drawer count for desk/cabinet/TV-stand/nightstand templates (default: 3)",
    )
    parser.add_argument(
        "--door-count", type=int, default=2,
        help="Door count for cabinet templates (default: 2)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the selected template and child command without generating files",
    )
    return parser.parse_args()


def validate_inputs(args: argparse.Namespace) -> tuple[float, float, float]:
    if not args.image.is_file():
        raise ValueError(f"input image does not exist: {args.image}")
    try:
        with Image.open(args.image) as image:
            image.verify()
    except (OSError, UnidentifiedImageError) as exc:
        raise ValueError(f"invalid image: {args.image}") from exc

    dimensions = tuple(float(value) for value in args.dimensions_m)
    if min(dimensions) <= 0:
        raise ValueError("all dimensions must be greater than zero")
    if args.points is not None and args.points < 1_000:
        raise ValueError("--points must be at least 1000")
    if args.drawer_open_m < 0:
        raise ValueError("--drawer-open-m cannot be negative")
    if args.shelf_count < 0 or args.drawer_count < 0 or args.door_count < 0:
        raise ValueError("shelf, drawer, and door counts cannot be negative")
    return dimensions


def image_structure_measurements(path: Path) -> dict[str, float]:
    """Estimate foreground coverage and enclosed background holes.

    This is deliberately only a routing heuristic.  It does not reconstruct
    geometry and an explicit --type always takes precedence.
    """
    with Image.open(path) as source:
        rgba = np.asarray(source.convert("RGBA"), dtype=np.uint8)
    rgb = rgba[:, :, :3].astype(np.float32)
    alpha = rgba[:, :, 3]
    height, width = alpha.shape

    if int(alpha.min()) < 255:
        foreground = alpha >= 32
    else:
        border = np.concatenate(
            [rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]], axis=0
        )
        background_color = np.median(border, axis=0)
        distance = np.linalg.norm(rgb - background_color, axis=2)
        foreground = distance >= 24.0

    mask = (foreground.astype(np.uint8) * 255)
    kernel = np.ones((3, 3), dtype=np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    foreground = mask > 0
    ys, xs = np.where(foreground)
    if len(xs) == 0:
        return {
            "foreground_ratio": 0.0,
            "enclosed_background_ratio": 0.0,
            "dark_foreground_ratio": 0.0,
        }

    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    cropped_foreground = foreground[y0:y1, x0:x1]
    cropped_background = (~cropped_foreground).astype(np.uint8)
    count, labels = cv2.connectedComponents(cropped_background, connectivity=8)
    enclosed_pixels = 0
    for label in range(1, count):
        component = labels == label
        touches_edge = bool(
            component[0].any()
            or component[-1].any()
            or component[:, 0].any()
            or component[:, -1].any()
        )
        if not touches_edge:
            enclosed_pixels += int(component.sum())

    crop_area = max(1, cropped_foreground.size)
    luminance = (
        rgb[:, :, 0] * 0.2126
        + rgb[:, :, 1] * 0.7152
        + rgb[:, :, 2] * 0.0722
    )
    foreground_luminance = luminance[foreground]
    dark_ratio = float(np.mean(foreground_luminance < 100.0))
    return {
        "foreground_ratio": float(cropped_foreground.mean()),
        "enclosed_background_ratio": enclosed_pixels / crop_area,
        "dark_foreground_ratio": dark_ratio,
        "image_aspect_ratio": width / max(1, height),
    }


def classify_furniture(
    requested_type: str,
    image: Path,
    dimensions: tuple[float, float, float],
) -> Classification:
    if requested_type != "auto":
        return Classification(
            furniture_type=requested_type,
            method="explicit",
            confidence=1.0,
            measurements={},
            explanation=f"selected by --type {requested_type}",
        )

    width, height, depth_or_length = dimensions
    measurements = image_structure_measurements(image)
    measurements.update(
        {
            "width_m": width,
            "height_m": height,
            "depth_or_length_m": depth_or_length,
        }
    )

    # A bed is horizontally dominant and its length is usually much greater
    # than its frame height.  Dimensions are more reliable than image pixels.
    if (
        depth_or_length >= 1.40
        and height <= 0.90
        and depth_or_length >= width * 0.85
    ):
        return Classification(
            furniture_type="bed",
            method="dimensions+image_heuristic",
            confidence=0.90,
            measurements=measurements,
            explanation="low horizontal form and long depth/length indicate a bed",
        )

    hole_ratio = measurements["enclosed_background_ratio"]
    foreground_ratio = measurements["foreground_ratio"]
    dark_ratio = measurements["dark_foreground_ratio"]
    if (
        hole_ratio >= 0.06
        and (foreground_ratio <= 0.60 or dark_ratio >= 0.50)
    ) or (foreground_ratio <= 0.48 and dark_ratio >= 0.60):
        selected = "shelf" if height < 1.0 else "open_shelf"
        return Classification(
            furniture_type=selected,
            method="dimensions+image_heuristic",
            confidence=min(0.92, 0.68 + hole_ratio),
            measurements=measurements,
            explanation="large open regions inside a vertical frame indicate a shelf",
        )

    if height >= 1.25:
        selected = "wardrobe" if depth_or_length >= 0.42 else "bookshelf"
        return Classification(
            furniture_type=selected,
            method="dimensions+image_heuristic",
            confidence=0.70,
            measurements=measurements,
            explanation="tall vertical proportions indicate wardrobe or bookshelf furniture",
        )

    if (
        0.60 <= height <= 1.25
        and width <= 1.20
        and depth_or_length <= 0.65
        and foreground_ratio >= 0.65
    ):
        return Classification(
            furniture_type="drawer_cabinet",
            method="dimensions+image_heuristic",
            confidence=0.74,
            measurements=measurements,
            explanation="dense solid front with repeated enclosed pulls indicates drawer storage",
        )

    if width <= 0.70 and 0.65 <= height <= 1.20 and depth_or_length <= 0.70:
        return Classification(
            furniture_type="chair",
            method="dimensions+image_heuristic",
            confidence=0.68,
            measurements=measurements,
            explanation="compact seating-sized dimensions indicate a hard-surface chair",
        )

    if height <= 0.75 and width <= 0.85:
        return Classification(
            furniture_type="nightstand",
            method="dimensions+image_heuristic",
            confidence=0.66,
            measurements=measurements,
            explanation="small low cabinet proportions indicate a nightstand",
        )

    if height <= 0.65 and width >= 1.0 and depth_or_length <= 0.60:
        return Classification(
            furniture_type="tv_stand",
            method="dimensions+image_heuristic",
            confidence=0.66,
            measurements=measurements,
            explanation="wide, low, shallow proportions indicate a TV stand",
        )

    if 0.65 <= height <= 0.95 and width >= 0.80 and depth_or_length >= 0.45:
        return Classification(
            furniture_type="table",
            method="dimensions+image_heuristic",
            confidence=0.64,
            measurements=measurements,
            explanation="work-surface height and horizontal proportions indicate a table",
        )

    if 0.55 <= height <= 1.25 and depth_or_length <= 0.65:
        return Classification(
            furniture_type="drawer_cabinet",
            method="dimensions+image_heuristic",
            confidence=0.58,
            measurements=measurements,
            explanation="medium-height solid cabinet proportions indicate drawer storage",
        )

    return Classification(
        furniture_type="cabinet",
        method="dimensions+image_heuristic",
        confidence=0.72,
        measurements=measurements,
        explanation="solid hard-surface silhouette falls back to a generic cabinet",
    )


def inferred_mattress_dimensions(
    frame_dimensions: tuple[float, float, float]
) -> tuple[float, float, float]:
    width, height, length = frame_dimensions
    mattress_width = max(0.05, width - min(0.08, width * 0.06))
    mattress_length = max(0.05, length - min(0.08, length * 0.05))
    mattress_thickness = min(0.22, max(0.12, height * 0.30))
    if mattress_width >= width or mattress_length >= length:
        raise ValueError("cannot infer a mattress smaller than the supplied bed frame")
    return mattress_width, mattress_thickness, mattress_length


def template_command(
    args: argparse.Namespace,
    furniture_type: str,
    dimensions: tuple[float, float, float],
) -> list[str]:
    command = [sys.executable, str(TEMPLATE_SCRIPTS[furniture_type]), str(args.image)]
    if furniture_type == "bed":
        mattress = (
            tuple(float(value) for value in args.mattress_dimensions_m)
            if args.mattress_dimensions_m
            else inferred_mattress_dimensions(dimensions)
        )
        command.extend(
            [
                "--frame-dimensions-m",
                *(str(value) for value in dimensions),
                "--mattress-dimensions-m",
                *(str(value) for value in mattress),
                "--drawer-open-m",
                str(args.drawer_open_m),
            ]
        )
        if args.points is not None:
            command.extend(
                [
                    "--frame-points", str(max(1_000, round(args.points * 0.40))),
                    "--mattress-points", str(max(1_000, round(args.points * 0.30))),
                    # Two drawer states are exported, so each receives 15%.
                    "--drawer-points", str(max(1_000, round(args.points * 0.15))),
                ]
            )
    else:
        command.extend(["--dimensions-m", *(str(value) for value in dimensions)])
        if args.points is not None and furniture_type == "wardrobe":
            command.extend(
                [
                    "--body-points", str(max(1_000, round(args.points * 0.40))),
                    # Two doors are exported, so each receives 30%.
                    "--door-points", str(max(1_000, round(args.points * 0.30))),
                ]
            )
        elif args.points is not None:
            command.extend(["--points", str(args.points)])
    command.extend(["--output-dir", str(args.output_dir)])
    return command


def main() -> None:
    args = parse_args()
    try:
        dimensions = validate_inputs(args)
        classification = classify_furniture(args.type, args.image, dimensions)
        command = (
            template_command(args, classification.furniture_type, dimensions)
            if classification.furniture_type in TEMPLATE_SCRIPTS
            else None
        )
    except ValueError as exc:
        raise SystemExit(f"invalid input: {exc}") from exc

    print(
        f"Selected template: {classification.furniture_type} "
        f"({classification.method}, confidence={classification.confidence:.2f})"
    )
    print(f"Reason: {classification.explanation}")
    if classification.method != "explicit":
        print("Auto selection is heuristic; use --type to override an incorrect choice.")
    if command is not None:
        print("Command:", " ".join(command))
    else:
        print(f"Template library: {classification.furniture_type}")
    if args.dry_run:
        return

    if command is not None:
        subprocess.run(command, check=True)
        template_source = TEMPLATE_SCRIPTS[classification.furniture_type].name
    else:
        total_points = args.points or 60_000
        result = export_template(
            classification.furniture_type,
            args.image,
            args.output_dir,
            dimensions,
            total_points,
            args.shelf_count,
            args.drawer_count,
            args.door_count,
        )
        template_source = "parametric_furniture_templates.py"
        print(
            f"Wrote {result['point_count']:,} points in {result['part_count']} part(s): "
            f"{result['ply']}"
        )
    target = args.output_dir.resolve()
    target.mkdir(parents=True, exist_ok=True)
    dispatch = {
        "format_version": 1,
        "entrypoint": "build_parametric_furniture.py",
        "source_image": str(args.image.resolve()),
        "requested_type": args.type,
        "selected_type": classification.furniture_type,
        "selection_method": classification.method,
        "selection_confidence": classification.confidence,
        "selection_explanation": classification.explanation,
        "measurements": classification.measurements,
        "dimensions_m": list(dimensions),
        "template_source": template_source,
        "parameters": {
            "shelf_count": args.shelf_count,
            "drawer_count": args.drawer_count,
            "door_count": args.door_count,
        },
    }
    (target / "parametric_dispatch.json").write_text(
        json.dumps(dispatch, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"Dispatch metadata: {target / 'parametric_dispatch.json'}")


if __name__ == "__main__":
    main()
