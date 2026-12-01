#!/usr/bin/env python3
"""One-command PNG/JPG/WebP -> Stable Fast 3D GLB -> coloured PLY pipeline."""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, UnidentifiedImageError


PROJECT_DIR = Path(__file__).resolve().parent
MODULE_DIR = PROJECT_DIR.parent  # module_b/: third_party/, .venv-sf3d/, output/
DEFAULT_SF3D_DIR = MODULE_DIR / "third_party" / "stable-fast-3d"
DEFAULT_SF3D_PYTHON = MODULE_DIR / ".venv-sf3d" / "bin" / "python"
CONVERTER = PROJECT_DIR / "convert_mesh_to_pointcloud.py"
SUPPORTED_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp"}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate a GLB and point cloud directly from one PNG/JPG/WebP image."
    )
    parser.add_argument(
        "image", type=Path, help="Furniture image (.png/.jpg/.jpeg/.webp)"
    )
    parser.add_argument(
        "--output-dir", type=Path, default=MODULE_DIR / "output",
        help="Persistent result directory",
    )
    parser.add_argument("--points", type=int, default=50_000)
    parser.add_argument("--transform", type=Path, help="Optional Module B -> A transform")
    parser.add_argument(
        "--dimensions-m",
        type=float,
        nargs=3,
        metavar=("WIDTH", "HEIGHT", "DEPTH"),
        help="Optional real width, height, and depth in meters",
    )
    parser.add_argument("--object-id", type=int, default=1)
    parser.add_argument("--texture-resolution", type=int, default=1024)
    parser.add_argument("--foreground-ratio", type=float, default=0.85)
    parser.add_argument("--device", choices=("cuda", "mps", "cpu"), default="cuda")
    parser.add_argument("--remesh", choices=("none", "triangle", "quad"), default="none")
    parser.add_argument("--target-vertex-count", type=int, default=-1)
    parser.add_argument(
        "--sf3d-dir", type=Path, default=DEFAULT_SF3D_DIR,
        help="Official Stability-AI/stable-fast-3d checkout",
    )
    parser.add_argument(
        "--sf3d-python", type=Path,
        help="Python containing SF3D dependencies (default: project .venv-sf3d if present)",
    )
    parser.add_argument(
        "--sf3d-runner", type=Path,
        help="Override official run.py; intended for testing or a compatible local runner",
    )
    return parser.parse_args()


def validate_image(path: Path) -> tuple[int, int, str]:
    if not path.is_file():
        raise ValueError(f"input image does not exist: {path}")
    if path.suffix.lower() not in SUPPORTED_SUFFIXES:
        raise ValueError("input must be .png, .jpg, .jpeg, or .webp")
    try:
        with Image.open(path) as image:
            width, height = image.size
            image_format = image.format or path.suffix[1:].upper()
            image.verify()
    except (OSError, UnidentifiedImageError) as exc:
        raise ValueError(f"invalid or corrupted image: {path}") from exc
    if width < 64 or height < 64:
        raise ValueError(f"image is too small ({width}x{height}); minimum is 64x64")
    return width, height, image_format


def safe_stem(path: Path) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", path.stem).strip("._")
    return stem or "object"


def resolve_runtime(args: argparse.Namespace) -> tuple[Path, Path]:
    runner = args.sf3d_runner or (args.sf3d_dir / "run.py")
    if not runner.is_file():
        raise ValueError(
            f"Stable Fast 3D runner not found: {runner}\n"
            f"Run: bash {MODULE_DIR / 'setup' / 'setup_sf3d.sh'} (Linux) or setup_sf3d_mac.sh (macOS)"
        )
    if args.sf3d_python:
        python = args.sf3d_python
    elif DEFAULT_SF3D_PYTHON.is_file():
        python = DEFAULT_SF3D_PYTHON
    else:
        python = Path(sys.executable)
    if not python.is_file():
        raise ValueError(f"SF3D Python executable not found: {python}")
    # Do not resolve the Python symlink: resolving .venv/bin/python to the
    # system interpreter discards the virtual environment's site-packages.
    return runner.resolve(), python.expanduser().absolute()


def run_checked(command: list[str], stage: str) -> None:
    print(f"[{stage}] {' '.join(command)}", flush=True)
    try:
        subprocess.run(command, check=True)
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(f"{stage} failed with exit code {exc.returncode}") from exc


def main() -> None:
    args = parse_args()
    try:
        width, height, image_format = validate_image(args.image)
        if args.points <= 0:
            raise ValueError("--points must be positive")
        if not 0 < args.foreground_ratio <= 1:
            raise ValueError("--foreground-ratio must be in (0, 1]")
        if args.dimensions_m and any(value <= 0 for value in args.dimensions_m):
            raise ValueError("--dimensions-m values must be greater than zero")
        runner, sf3d_python = resolve_runtime(args)
    except ValueError as exc:
        raise SystemExit(f"input error: {exc}") from exc

    name = safe_stem(args.image)
    result_dir = args.output_dir.resolve() / name
    result_dir.mkdir(parents=True, exist_ok=True)
    output_glb = result_dir / f"{name}.glb"
    output_ply = result_dir / f"{name}.ply"
    display_glb = result_dir / f"{name}_display.glb"
    processed_png = result_dir / f"{name}_processed.png"
    print(f"Input: {args.image} ({width}x{height}, {image_format})")

    try:
        with tempfile.TemporaryDirectory(prefix="sf3d_") as temporary:
            sf3d_output = Path(temporary) / "output"
            command = [
                str(sf3d_python), str(runner), str(args.image.resolve()),
                "--output-dir", str(sf3d_output),
                "--foreground-ratio", str(args.foreground_ratio),
                "--texture-resolution", str(args.texture_resolution),
                "--remesh_option", args.remesh,
                "--target_vertex_count", str(args.target_vertex_count),
                "--device", args.device,
            ]
            run_checked(command, "1/2 Stable Fast 3D")
            generated_glb = sf3d_output / "0" / "mesh.glb"
            if not generated_glb.is_file() or generated_glb.stat().st_size == 0:
                raise RuntimeError(f"SF3D did not create the expected mesh: {generated_glb}")
            shutil.copy2(generated_glb, output_glb)
            generated_input = sf3d_output / "0" / "input.png"
            if generated_input.is_file():
                shutil.copy2(generated_input, processed_png)

        convert_command = [
            str(sf3d_python), str(CONVERTER), str(output_glb), str(output_ply),
            "--points", str(args.points), "--object-id", str(args.object_id),
            "--mesh-out", str(display_glb),
        ]
        if args.transform:
            convert_command.extend(["--transform", str(args.transform.resolve())])
        if args.dimensions_m:
            convert_command.extend(
                ["--dimensions-m", *(str(value) for value in args.dimensions_m)]
            )
        run_checked(convert_command, "2/2 Mesh to point cloud")
    except (OSError, RuntimeError) as exc:
        raise SystemExit(f"pipeline failed: {exc}") from exc

    print("Done")
    print(f"GLB: {output_glb}")
    print(f"PLY: {output_ply}")
    print(f"Display GLB: {display_glb}")
    print(f"Metadata: {output_ply.with_suffix('.ply.json')}")


if __name__ == "__main__":
    main()
