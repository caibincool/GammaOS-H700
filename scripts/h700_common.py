"""Shared model tiers and universal optimization registry for H700 GammaOS builds."""
from __future__ import annotations

from pathlib import Path

NO_STICK_MODELS: tuple[str, ...] = (
    "rg28xx",
    "rgsp",
    "rg35xxsp",
    "rg35xxplus",
    "rg34xx",
)

WITH_STICK_MODELS: tuple[str, ...] = (
    "rg35xxh",
    "rg34xxsp",
    "rg34xxsp-2GB",
    "rg40xxh",
    "rg40xxv",
    "rg35xxpro",
    "rgcubexx",
)

ALL_MODELS: tuple[str, ...] = NO_STICK_MODELS + WITH_STICK_MODELS

UNIVERSAL_MODULES: tuple[str, ...] = (
    "h700_power_opt",
    "h700_magisk",
    "h700_bluetooth",
    "h700_gamma_apps",
    "h700_grow_userdata",
    "h700_image_shrink",
    "h700_share_input",
    "build_h700_retroarch_lite",
)


def extract_model_name(image_name: str) -> str:
    """Return normalized H700 model key from an image filename or model name."""
    name = Path(image_name).name
    if name.startswith("GammaOS-H700-"):
        name = name.removeprefix("GammaOS-H700-")
    if name.endswith(".img"):
        name = name.removesuffix(".img")
    return name


def is_no_stick_model(image_name: str) -> bool:
    """Return True for H700 devices without analog sticks."""
    return extract_model_name(image_name) in NO_STICK_MODELS


def is_with_stick_model(image_name: str) -> bool:
    """Return True for H700 devices with analog sticks."""
    return extract_model_name(image_name) in WITH_STICK_MODELS


def resolve_images(
    image_dir: Path,
    *,
    tier: str = "all",
    explicit_images: list[str] | None = None,
) -> list[str]:
    """Resolve target image filenames filtered by hardware tier ('all', 'no-stick', 'with-stick')."""
    if explicit_images:
        candidates = explicit_images
    else:
        candidates = [f"GammaOS-H700-{m}.img" for m in ALL_MODELS if (image_dir / f"GammaOS-H700-{m}.img").exists()]

    if tier == "no-stick":
        return [c for c in candidates if is_no_stick_model(c)]
    if tier == "with-stick":
        return [c for c in candidates if is_with_stick_model(c)]
    return candidates
