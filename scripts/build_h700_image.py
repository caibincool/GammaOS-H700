"""Unified open-source H700 GammaOS image builder: FreeDeck vs ES-DE editions, no-stick vs with-stick tiers.

All universal optimizations (h700_power_opt, h700_magisk, h700_bluetooth, h700_gamma_apps,
h700_grow_userdata, h700_image_shrink, h700_share_input, Lite RetroArch) apply to both editions.
User-supplied base images and optional external APKs/binaries are loaded from configured paths
(see `scripts/h700_paths.py` and `resources/README.md`).
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from h700_common import ALL_MODELS, NO_STICK_MODELS, WITH_STICK_MODELS, resolve_images
from h700_paths import SCRIPTS_DIR, base_image_dir


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Unified H700 GammaOS image builder (FreeDeck / ES-DE editions, no-stick / with-stick tiers)."
    )
    parser.add_argument(
        "--edition",
        choices=("freedeck", "esde"),
        required=True,
        help="Target frontend edition: freedeck (FreeDeck + Home.apk) or esde (ES-DE + Home.apk).",
    )
    parser.add_argument(
        "--tier",
        choices=("all", "no-stick", "with-stick"),
        default="all",
        help="Hardware tier filter: no-stick (no PSP/PS2/Wii/Switch), with-stick (full), or all.",
    )
    parser.add_argument(
        "--image-dir",
        type=Path,
        default=None,
        help="Directory containing GammaOS-H700-*.img base files (defaults to GAMMAOS_IMAGE_DIR or resources/images/<edition>).",
    )
    parser.add_argument(
        "--images",
        nargs="+",
        default=None,
        help="Specific image filenames or model names (e.g. rg28xx or GammaOS-H700-rg28xx.img).",
    )
    parser.add_argument("--source-dir", type=Path, help="ES-DE input directory. Defaults to --image-dir.")
    parser.add_argument("--force-vendor", action="store_true", help="Force rebuild of vendor partition.")
    parser.add_argument("--skip-userdata", action="store_true", help="Skip userdata modifications.")
    parser.add_argument("--no-auto-shrink", action="store_true", help="Disable automatic userdata shrinking.")
    parser.add_argument("--replace-existing", action="store_true", help="Allow overwriting existing output images.")
    args = parser.parse_args(argv)

    if args.edition == "freedeck" and args.source_dir is not None:
        parser.error("--source-dir is only supported with --edition esde")
    if args.edition == "esde" and args.skip_userdata:
        parser.error("--skip-userdata is only supported with --edition freedeck; ES-DE rebuilds its game library")

    image_dir = args.image_dir or base_image_dir(args.edition)

    normalized_explicit = None
    if args.images:
        normalized_explicit = [
            img if img.endswith(".img") else f"GammaOS-H700-{img}.img"
            for img in args.images
        ]

    source_dir = args.source_dir or image_dir
    if normalized_explicit:
        for name in normalized_explicit:
            if Path(name).name != name or not (source_dir / name).is_file():
                parser.error(f"Image not found in {source_dir}: {name}")
    selected = resolve_images(source_dir, tier=args.tier, explicit_images=normalized_explicit)
    if not selected:
        print(
            f"No matching images found in {source_dir} for tier={args.tier} "
            f"(no-stick={NO_STICK_MODELS}, with-stick={WITH_STICK_MODELS}).",
            file=sys.stderr,
        )
        return 1

    if args.edition == "freedeck":
        cmd = [
            sys.executable,
            str(SCRIPTS_DIR / "integrate_freedeck_h700.py"),
            "--image-dir",
            str(image_dir),
            "--images",
            *selected,
        ]
        if args.force_vendor:
            cmd.append("--force-vendor")
        if args.skip_userdata:
            cmd.append("--skip-userdata")
        if args.no_auto_shrink:
            cmd.append("--no-auto-shrink")
    else:
        cmd = [
            sys.executable,
            str(SCRIPTS_DIR / "build_h700_share_image.py"),
            "--image-dir",
            str(image_dir),
            "--images",
            *selected,
            "--lite-retroarch",
        ]
        if args.source_dir is None:
            cmd.append("--in-place")
        else:
            cmd.extend(("--source-dir", str(source_dir)))
        if args.no_auto_shrink:
            cmd.append("--no-auto-shrink")
        if args.replace_existing:
            cmd.append("--replace-existing")

    print(
        f"[build_h700_image] edition={args.edition} tier={args.tier} "
        f"models={len(selected)}/{len(ALL_MODELS)} -> {' '.join(selected)}"
    )
    return subprocess.call(cmd)


if __name__ == "__main__":
    raise SystemExit(main())
