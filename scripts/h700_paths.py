"""Configurable path & toolchain resolver for open-source GammaOS H700 builds.

All external directories (base images, user-supplied APKs/binaries, e2fsprogs, Android SDK
build tools) are resolved from environment variables or repository-relative defaults,
never hardcoded personal paths.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = Path(__file__).resolve().parent
RESOURCES_DIR = Path(os.environ.get("GAMMAOS_RESOURCES_DIR", ROOT / "resources"))
OUTPUT_DIR = Path(os.environ.get("GAMMAOS_OUTPUT_DIR", ROOT / "output"))
WORK_DIR = Path(os.environ.get("GAMMAOS_WORK_DIR", ROOT / "work"))
SYSTEM_DIR = ROOT / "system"
APPS_DIR = ROOT / "apps"


def find_tool(env_var: str, binary_name: str, fallback_dir: Path | None = None) -> str:
    """Resolve an external CLI tool from env var, PATH, or optional fallback dir."""
    explicit = os.environ.get(env_var)
    if explicit:
        return explicit
    if fallback_dir is not None:
        candidate = fallback_dir / binary_name
        if candidate.exists():
            return str(candidate)
    found = shutil.which(binary_name)
    return found or binary_name


def e2fsprogs_bin_dir() -> Path | None:
    """Return directory containing debugfs/e2fsck/resize2fs if configured via E2FSPROGS_BIN."""
    val = os.environ.get("E2FSPROGS_BIN")
    return Path(val) if val else None


def base_image_dir(edition: str = "esde") -> Path:
    """Return directory containing base GammaOS-H700-*.img files."""
    env_key = "GAMMAOS_IMAGE_DIR"
    if os.environ.get(env_key):
        return Path(os.environ[env_key])
    edition_key = f"GAMMAOS_{edition.upper()}_IMAGE_DIR"
    if os.environ.get(edition_key):
        return Path(os.environ[edition_key])
    return RESOURCES_DIR / "images" / edition


def android_build_tool(env_var: str, name: str) -> str:
    """Resolve apktool / zipalign / apksigner from env var or PATH."""
    return find_tool(env_var, name)


def android_keystore() -> Path:
    """Resolve signing keystore from GAMMAOS_KEYSTORE or ~/.android/debug.keystore."""
    if os.environ.get("GAMMAOS_KEYSTORE"):
        return Path(os.environ["GAMMAOS_KEYSTORE"])
    return Path.home() / ".android" / "debug.keystore"
