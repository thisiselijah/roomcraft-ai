#!/usr/bin/env python3
"""Segment a furniture-set image and reconstruct every instance independently."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw
from ultralytics import YOLO


PROJECT_DIR = Path(__file__).resolve().parent
MODULE_DIR = PROJECT_DIR.parent  # module_b/: models/, output/
SINGLE_OBJECT_PIPELINE = PROJECT_DIR / "image_to_pointcloud.py"
MESH_CONVERTER = PROJECT_DIR / "convert_mesh_to_pointcloud.py"
SUPPORTED_LABELS = {"chair": "chair", "dining table": "table"}


@dataclass
class Detection:
    label: str
    confidence: float
    box: np.ndarray
    mask: np.ndarray

    @property
    def area(self) -> float:
        width = max(float(self.box[2] - self.box[0]), 0.0)
        height = max(float(self.box[3] - self.box[1]), 0.0)
        return width * height


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument(
        "--output-dir", type=Path, default=MODULE_DIR / "output",
        help="Parent output directory",
    )
    parser.add_argument("--seg-model", default=str(MODULE_DIR / "models" / "yolo11s-seg.pt"))
    parser.add_argument("--confidence", type=float, default=0.15)
    parser.add_argument("--points", type=int, default=50_000)
    parser.add_argument("--device", default="cuda")
    parser.add_argument("--segment-only", action="store_true")
    parser.add_argument(
        "--reuse-class-prototypes",
        action="store_true",
        help="Reconstruct the best instance per class once, then create independent copies",
    )
    return parser.parse_args()


def intersection_over_smaller(first: np.ndarray, second: np.ndarray) -> float:
    x1 = max(float(first[0]), float(second[0]))
    y1 = max(float(first[1]), float(second[1]))
    x2 = min(float(first[2]), float(second[2]))
    y2 = min(float(first[3]), float(second[3]))
    intersection = max(x2 - x1, 0.0) * max(y2 - y1, 0.0)
    area_first = max(float(first[2] - first[0]), 0.0) * max(
        float(first[3] - first[1]), 0.0
    )
    area_second = max(float(second[2] - second[0]), 0.0) * max(
        float(second[3] - second[1]), 0.0
    )
    return intersection / max(min(area_first, area_second), 1e-9)


def remove_contained_duplicates(detections: list[Detection]) -> list[Detection]:
    """Prefer the larger instance when a partial-object box is inside another."""
    kept: list[Detection] = []
    for candidate in sorted(detections, key=lambda item: item.area, reverse=True):
        duplicate = any(
            candidate.label == accepted.label
            and intersection_over_smaller(candidate.box, accepted.box) >= 0.85
            for accepted in kept
        )
        if not duplicate:
            kept.append(candidate)
    return kept


def detect_instances(args: argparse.Namespace) -> list[Detection]:
    result = YOLO(args.seg_model).predict(
        str(args.image),
        classes=[56, 60],  # COCO: chair, dining table
        conf=args.confidence,
        imgsz=640,
        retina_masks=True,
        device=0 if args.device == "cuda" else args.device,
        verbose=False,
    )[0]
    if result.masks is None:
        raise RuntimeError("instance segmentation returned boxes but no masks")
    detections: list[Detection] = []
    for class_id, confidence, box, mask in zip(
        result.boxes.cls.cpu().numpy(),
        result.boxes.conf.cpu().numpy(),
        result.boxes.xyxy.cpu().numpy(),
        result.masks.data.cpu().numpy(),
        strict=True,
    ):
        raw_label = result.names[int(class_id)]
        if raw_label not in SUPPORTED_LABELS:
            continue
        detections.append(
            Detection(
                SUPPORTED_LABELS[raw_label],
                float(confidence),
                np.asarray(box, dtype=float),
                np.asarray(mask > 0.5, dtype=bool),
            )
        )
    detections = remove_contained_duplicates(detections)
    return sorted(
        detections,
        key=lambda item: (
            0 if item.label == "table" else 1,
            float(item.box[0] + item.box[2]) / 2,
        ),
    )


def make_cutout(image: Image.Image, detection: Detection) -> Image.Image:
    rgba = np.asarray(image.convert("RGBA")).copy()
    if detection.mask.shape != rgba.shape[:2]:
        mask_image = Image.fromarray(detection.mask.astype(np.uint8) * 255)
        mask_image = mask_image.resize(image.size, Image.Resampling.NEAREST)
        mask = np.asarray(mask_image) > 127
    else:
        mask = detection.mask
    rgba[..., 3] = np.where(mask, 255, 0).astype(np.uint8)

    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        raise RuntimeError(f"empty mask for {detection.label}")
    width = int(xs.max() - xs.min() + 1)
    height = int(ys.max() - ys.min() + 1)
    padding = max(int(max(width, height) * 0.10), 8)
    left = max(int(xs.min()) - padding, 0)
    top = max(int(ys.min()) - padding, 0)
    right = min(int(xs.max()) + padding + 1, image.width)
    bottom = min(int(ys.max()) + padding + 1, image.height)
    crop = Image.fromarray(rgba, mode="RGBA").crop((left, top, right, bottom))

    side = max(crop.size)
    canvas = Image.new("RGBA", (side, side), (255, 255, 255, 0))
    canvas.alpha_composite(crop, ((side - crop.width) // 2, (side - crop.height) // 2))
    return canvas


def save_segmentation_preview(
    image: Image.Image, detections: list[Detection], output: Path
) -> None:
    palette = [(37, 99, 235), (220, 38, 38), (22, 163, 74), (147, 51, 234), (234, 88, 12)]
    composite = np.asarray(image.convert("RGBA")).copy()
    for index, detection in enumerate(detections):
        color = np.array(palette[index % len(palette)], dtype=np.uint8)
        composite[detection.mask, :3] = (
            composite[detection.mask, :3].astype(float) * 0.55 + color * 0.45
        ).astype(np.uint8)
    preview = Image.fromarray(composite, mode="RGBA")
    draw = ImageDraw.Draw(preview)
    counters: dict[str, int] = {}
    for detection in detections:
        counters[detection.label] = counters.get(detection.label, 0) + 1
        name = f"{detection.label}_{counters[detection.label]:02d}"
        box = tuple(float(value) for value in detection.box)
        draw.rectangle(box, outline=(15, 23, 42, 255), width=2)
        draw.text(
            (box[0] + 3, box[1] + 3),
            f"{name} {detection.confidence:.2f}",
            fill=(15, 23, 42, 255),
            stroke_width=2,
            stroke_fill=(255, 255, 255, 255),
        )
    preview.convert("RGB").save(output)


def run_reconstruction(
    cutout: Path,
    objects_dir: Path,
    object_id: int,
    args: argparse.Namespace,
) -> tuple[Path, Path]:
    command = [
        sys.executable,
        str(SINGLE_OBJECT_PIPELINE),
        str(cutout),
        "--output-dir", str(objects_dir),
        "--points", str(args.points),
        "--object-id", str(object_id),
        "--device", args.device,
        "--sf3d-python", sys.executable,
    ]
    print(f"[reconstruct {cutout.stem}]", flush=True)
    subprocess.run(command, check=True)
    result_dir = objects_dir / cutout.stem
    return result_dir / f"{cutout.stem}.glb", result_dir / f"{cutout.stem}.ply"


def instantiate_prototype(
    source_glb: Path,
    name: str,
    objects_dir: Path,
    object_id: int,
    args: argparse.Namespace,
) -> tuple[Path, Path]:
    target_dir = objects_dir / name
    target_dir.mkdir(parents=True, exist_ok=True)
    target_glb = target_dir / f"{name}.glb"
    target_ply = target_dir / f"{name}.ply"
    shutil.copy2(source_glb, target_glb)
    subprocess.run(
        [
            sys.executable,
            str(MESH_CONVERTER),
            str(target_glb),
            str(target_ply),
            "--points", str(args.points),
            "--object-id", str(object_id),
            "--mesh-out", str(target_dir / f"{name}_display.glb"),
        ],
        check=True,
    )
    return target_glb, target_ply


def main() -> None:
    args = parse_args()
    if not args.image.is_file():
        raise SystemExit(f"input image does not exist: {args.image}")
    if not 0 < args.confidence < 1:
        raise SystemExit("--confidence must be in (0, 1)")

    scene_dir = args.output_dir.resolve() / args.image.stem
    cutout_dir = scene_dir / "cutouts"
    objects_dir = scene_dir / "objects"
    cutout_dir.mkdir(parents=True, exist_ok=True)
    objects_dir.mkdir(parents=True, exist_ok=True)

    image = Image.open(args.image).convert("RGB")
    detections = detect_instances(args)
    if not detections:
        raise SystemExit("no chair or dining-table instances detected")
    save_segmentation_preview(image, detections, scene_dir / "segmentation_preview.png")

    counters: dict[str, int] = {}
    objects: list[dict[str, object]] = []
    for object_id, detection in enumerate(detections, start=1):
        counters[detection.label] = counters.get(detection.label, 0) + 1
        name = f"{detection.label}_{counters[detection.label]:02d}"
        cutout = cutout_dir / f"{name}.png"
        make_cutout(image, detection).save(cutout)
        item: dict[str, object] = {
            "name": name,
            "label": detection.label,
            "object_id": object_id,
            "confidence": detection.confidence,
            "source_bbox_xyxy": detection.box.tolist(),
            "cutout": str(cutout),
            "transform": np.eye(4).tolist(),
        }
        objects.append(item)

    if not args.segment_only:
        if args.reuse_class_prototypes:
            for label in sorted({str(item["label"]) for item in objects}):
                members = [item for item in objects if item["label"] == label]
                prototype = max(members, key=lambda item: float(item["confidence"]))
                prototype_glb, prototype_ply = run_reconstruction(
                    Path(str(prototype["cutout"])),
                    objects_dir,
                    int(prototype["object_id"]),
                    args,
                )
                prototype.update(
                    {
                        "prototype": str(prototype["name"]),
                        "glb": str(prototype_glb),
                        "ply": str(prototype_ply),
                    }
                )
                for item in members:
                    if item is prototype:
                        continue
                    glb, ply = instantiate_prototype(
                        prototype_glb,
                        str(item["name"]),
                        objects_dir,
                        int(item["object_id"]),
                        args,
                    )
                    item.update(
                        {
                            "prototype": str(prototype["name"]),
                            "glb": str(glb),
                            "ply": str(ply),
                        }
                    )
        else:
            for item in objects:
                glb, ply = run_reconstruction(
                    Path(str(item["cutout"])),
                    objects_dir,
                    int(item["object_id"]),
                    args,
                )
                item.update({"glb": str(glb), "ply": str(ply)})

    manifest = {
        "format_version": 1,
        "source_image": str(args.image.resolve()),
        "independently_movable": True,
        "coordinate_frame": "per_object_local",
        "units": "normalized",
        "objects": objects,
    }
    manifest_path = scene_dir / "scene_manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"Detected {len(objects)} independent objects")
    print(f"Manifest: {manifest_path}")
    print(f"Segmentation preview: {scene_dir / 'segmentation_preview.png'}")


if __name__ == "__main__":
    main()
