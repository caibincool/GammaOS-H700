"""Share-edition (分享整合) profile builder for GammaOS images.

Differences vs Self-Use (自用整合):
- Does NOT install freedeck-coffee / freedeck-home APKs or copy FreeDeck covers/scrapes.
- Keeps Daijishou enabled as default Home launcher.
- Removes demo/showcase ROMs and stages Daijishou-compatible covers matched only to imported ROMs.
- Preserves all RetroArch G v1.22.2, 512MB Swap, 1GB RAM, and H700 keylayout optimizations.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

ROM_DIR_MAP = {
    "FBNEO": ("fbneo", "arcade"),
    "FC": ("nes", "nes"),
    "GB": ("gb", "gb"),
    "GBA": ("gba", "gba"),
    "GBC": ("gbc", "gbc"),
    "PS": ("psx", "psx"),
    "SFC": ("snes", "snes"),
    "PSP": ("psp", "psp"),
}

DEMO_ROM_PATTERNS = (
    "demo",
    "homebrew",
    "test",
    "sample",
    "2048",
    "cave story",
)


def is_demo_rom(filename: str) -> bool:
    low = filename.lower()
    return any(tok in low for tok in DEMO_ROM_PATTERNS)


def prepare_daijisho_covers_for_roms(
    roms_src: Path,
    cover_cache: Path,
    out_dir: Path,
) -> dict:
    """Build clean Daijisho cover directory & manifest matched strictly to imported ROMs."""
    try:
        from PIL import Image
    except ImportError:
        Image = None
    out_covers = out_dir / "Daijisho" / "covers"
    if out_covers.exists():
        shutil.rmtree(out_covers)
    out_covers.mkdir(parents=True, exist_ok=True)

    index_path = cover_cache / "封面索引.json"
    by_key: dict[tuple[str, str], dict] = {}
    if index_path.exists():
        for entry in json.loads(index_path.read_text(encoding="utf-8")):
            plat = str(entry.get("platform", "")).lower()
            title = str(entry.get("title", ""))
            if plat and title:
                by_key[(plat, title)] = entry
                by_key[(plat, Path(title).stem)] = entry

    summary = {"platforms": {}, "total_roms": 0, "matched_covers": 0, "skipped_demos": 0}
    for src_folder, (dst_folder, daijisho_plat) in ROM_DIR_MAP.items():
        p_dir = roms_src / src_folder
        if not p_dir.exists():
            continue
        dst_cover_plat = out_covers / daijisho_plat
        dst_cover_plat.mkdir(parents=True, exist_ok=True)

        rom_count = 0
        cov_count = 0
        for rom in sorted(p_dir.iterdir()):
            if not rom.is_file() or rom.name == "metadata.pegasus.txt":
                continue
            if is_demo_rom(rom.name):
                summary["skipped_demos"] += 1
                continue
            rom_count += 1
            entry = by_key.get((dst_folder, rom.name)) or by_key.get((dst_folder, rom.stem))
            if not entry:
                continue
            # Prefer boxart cover_file for Daijisho (avoid physical cartridge decals)
            cf = entry.get("cover_file") or entry.get("label_file")
            if cf and (cover_cache / cf).exists():
                dst_png = dst_cover_plat / f"{rom.stem}.png"
                if Image is not None:
                    with Image.open(cover_cache / cf) as im:
                        im.convert("RGBA").save(dst_png, format="PNG")
                else:
                    shutil.copy2(cover_cache / cf, dst_png)
                cov_count += 1

        summary["platforms"][daijisho_plat] = {"roms": rom_count, "covers": cov_count}
        summary["total_roms"] += rom_count
        summary["matched_covers"] += cov_count

    manifest_path = out_dir / "Daijisho" / "daijisho_share_sync.json"
    manifest_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


SHARE_POST_SETUP_SH = """#!/system/bin/sh
# Share-edition GammaOS setup:
# - Keeps Daijishou enabled as default Home launcher (NO FreeDeck APK/covers)
# - Removes showcase/demo ROMs under /sdcard/ROMs
# - Preserves RetroArch G v1.22.2, 512MB Swap, 1GB RAM & keylayout optimizations

STATE=/data/share-post-setup
mkdir -p "$STATE"

# 1. Remove any demo/showcase ROMs if present
for d in /sdcard/ROMs/*; do
    [ -d "$d" ] || continue
    rm -f "$d"/*demo* "$d"/*Demo* "$d"/*sample* "$d"/*Sample* 2>/dev/null || true
done

# 2. Install Share-edition Home.apk (optional FreeDeck default-home switcher) & keep Daijishou as default Home
if [ -f /preinstall/Home.apk ] && ! pm path --user 0 local.gamma.freedeckhome 2>/dev/null | grep -q '^package:'; then
    pm install -r --user 0 /preinstall/Home.apk 2>/dev/null || true
fi
pm enable com.magneticchen.daijishou/.activities.BootstrapActivity 2>/dev/null || true
cmd package set-home-activity com.magneticchen.daijishou/.activities.BootstrapActivity 2>/dev/null || true

# 3. Disable bloat & tune 1GB RAM
pm disable-user --user 0 com.aurora.store 2>/dev/null || true
pm disable-user --user 0 org.lineageos.setupwizard 2>/dev/null || true
pm disable-user --user 0 com.android.tv.provision 2>/dev/null || true
settings put global window_animation_scale 0
settings put global transition_animation_scale 0
settings put global animator_duration_scale 0

touch "$STATE/complete"
"""
