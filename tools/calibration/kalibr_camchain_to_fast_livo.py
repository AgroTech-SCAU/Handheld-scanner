#!/usr/bin/env python3
"""Export one Kalibr camera chain entry to a FAST-LIVO2/vikit camera YAML.

Only intrinsics are exported. LiDAR-camera extrinsics (extrin_calib.Rcl/Pcl)
must come from a separate LiDAR-camera calibration and are not invented here.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

import yaml


def _camera_block(cam: dict, scale: float) -> dict:
    camera_model = cam.get("camera_model")
    distortion_model = cam.get("distortion_model")
    intrinsics = cam.get("intrinsics")
    distortion = cam.get("distortion_coeffs")
    resolution = cam.get("resolution")

    if camera_model != "pinhole":
        raise ValueError(
            f"only Kalibr camera_model 'pinhole' is supported, got {camera_model!r}"
        )
    if not (isinstance(intrinsics, list) and len(intrinsics) == 4):
        raise ValueError("intrinsics must be [fx, fy, cx, cy]")
    if not (isinstance(resolution, list) and len(resolution) == 2):
        raise ValueError("resolution must be [width, height]")
    if not isinstance(distortion, list):
        raise ValueError("distortion_coeffs is missing")

    fx, fy, cx, cy = (float(value) for value in intrinsics)
    width, height = (int(value) for value in resolution)
    block = {
        "width": width,
        "height": height,
        "scale": float(scale),
        "fx": fx,
        "fy": fy,
        "cx": cx,
        "cy": cy,
    }

    if distortion_model == "equidistant":
        if len(distortion) != 4:
            raise ValueError("equidistant distortion_coeffs must be [k1, k2, k3, k4]")
        block["model"] = "EquidistantCamera"
        for index, value in enumerate(distortion, start=1):
            block[f"k{index}"] = float(value)
    elif distortion_model == "radtan":
        if len(distortion) != 4:
            raise ValueError("radtan distortion_coeffs must be [k1, k2, p1, p2]")
        block["model"] = "Pinhole"
        for index, value in enumerate(distortion):
            block[f"d{index}"] = float(value)
    else:
        raise ValueError(
            f"unsupported distortion_model {distortion_model!r}; "
            "use 'equidistant' or 'radtan'"
        )
    return block


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("camchain", type=Path, help="Kalibr camchain-*.yaml")
    parser.add_argument(
        "--camera", default="cam0", help="camera key in the camchain (default: cam0)"
    )
    parser.add_argument(
        "--scale",
        type=float,
        default=1.0,
        help="image scale passed to vikit (default: 1.0 = full resolution)",
    )
    parser.add_argument("--output", type=Path, required=True, help="output YAML")
    args = parser.parse_args()

    data = yaml.safe_load(args.camchain.read_text(encoding="utf-8")) or {}
    if args.camera not in data:
        print(
            f"{args.camchain}: no camera key {args.camera!r}; "
            f"available: {', '.join(sorted(data))}",
            file=sys.stderr,
        )
        return 1

    try:
        camera = _camera_block(data[args.camera], args.scale)
    except (TypeError, ValueError) as exc:
        print(f"{args.camchain}: {exc}", file=sys.stderr)
        return 1

    payload = {"/**": {"ros__parameters": {"camera": camera}}}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        yaml.safe_dump(payload, sort_keys=False, allow_unicode=True),
        encoding="utf-8",
    )
    print(f"wrote {args.output}")
    print(
        "NOTE: extrin_calib.Rcl (9) / Pcl (3) and time offsets still require a "
        "measured LiDAR-camera calibration; pass them through calibration_config.",
        file=sys.stderr,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
