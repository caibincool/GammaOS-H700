"""Generate ES-DE androidapps tab and per-model RetroArch overlays for H700 Share images."""

from __future__ import annotations

import re
import shutil
import struct
import xml.etree.ElementTree as ET
import zlib
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

import build_h700_share_image as m
from h700_paths import RESOURCES_DIR, SYSTEM_DIR

OVERLAY_SRC = RESOURCES_DIR / "retroarch" / "overlays"
SWITCH_THEME_SRC = RESOURCES_DIR / "esde" / "themes" / "alekfull-nx-es-de"
SWITCH_THEME_NAME = "alekfull-nx-es-de"

ANDROID_APPS = [
    ("ARMSX2.app", "com.armsx2.nightly", "ARMSX2 (PS2模拟器)", True),
    ("PPSSPP.app", "org.ppsspp.ppsspp", "PPSSPP (PSP模拟器)", False),
    ("Dolphin.app", "org.dolphinemu.mmjr", "Dolphin MMJR2 (NGC/Wii模拟器)", False),
    ("Eden.app", "dev.legacy.eden_emulator", "Eden (Switch模拟器)", False),
    ("Azahar.app", "io.github.rfandango.azahar", "Azahar (3DS模拟器)", False),
    ("Aiwu.app", "com.aiwu.market", "爱吾模拟器", False),
    ("CoolApk.app", "com.coolapk.market", "酷安", False),
    ("Via.app", "mark.via.gp", "Via 浏览器", False),
    ("RetroArch.app", "com.retroarch.aarch64", "RetroArch (全能模拟器)", False),
    ("DraStic.app", "com.dsemu.drastic", "DraStic (NDS模拟器)", False),
    ("Flycast.app", "com.flycast.emulator", "Flycast (DC模拟器)", False),
    ("M64Plus FZ.app", "org.mupen64plusae.v3.fzurita", "M64Plus FZ (N64模拟器)", False),
    ("MiXplorer.app", "com.mixplorer", "MiXplorer (文件管理)", False),
    ("MT.app", "bin.mt.plus", "MT管理器 (文件管理)", False),
    ("GammaGamepadCheck.app", "com.gamma.h700.gamepadcheck", "手柄按键检测", False),
    ("Home.app", "local.gamma.freedeckhome", "Home (桌面切换)", False),
]

OVERLAY_FILES = (
    ("gb.cfg", "gb.png"),
    ("gbc.cfg", "gbc.png"),
    ("GBA_V.cfg", "GBA_V.png"),
    ("FC.cfg", "FC.png"),
    ("SFC.cfg", "SFC.png"),
    ("DGQ_Arcade_V.cfg", "DGQ_Arcade_V.png"),
)

# Model screen aspect groups:
# - 4:3 (640x480): rg28xx, rg35xxh, rg35xxsp, rgsp, rg35xxplus, rg35xxpro, rg40xxh, rg40xxv
# - 3:2 (720x480): rg34xx, rg34xxsp, rg34xxsp-2GB
# - 1:1 (720x720): rgcubexx
MODEL_ASPECT = {
    "rg28xx": "4:3",
    "rg35xxh": "4:3",
    "rg35xxsp": "4:3",
    "rgsp": "4:3",
    "rg35xxplus": "4:3",
    "rg35xxpro": "4:3",
    "rg40xxh": "4:3",
    "rg40xxv": "4:3",
    "rg34xx": "3:2",
    "rg34xxsp": "3:2",
    "rg34xxsp-2GB": "3:2",
    "rgcubexx": "1:1",
}

# RetroArch core directory overrides: (core_dir, platform_dir) -> overlay cfg filename or None
ASPECT_CORE_OVERLAYS = {
    "4:3": {
        ("Gambatte", "gb"): "gb.cfg",
        ("Gambatte", "gbc"): "gbc.cfg",
        ("mGBA", "gba"): "GBA_V.cfg",
        ("FCEUmm", "nes"): "FC.cfg",
        ("Nestopia", "nes"): "FC.cfg",
        ("Snes9x", "snes"): "SFC.cfg",
        ("FinalBurn Neo", "fbneo"): "DGQ_Arcade_V.cfg",
        ("MAME", "fbneo"): "DGQ_Arcade_V.cfg",
    },
    "3:2": {
        ("Gambatte", "gb"): "gb.cfg",
        ("Gambatte", "gbc"): "gbc.cfg",
        ("mGBA", "gba"): None,
        ("FCEUmm", "nes"): None,
        ("Nestopia", "nes"): None,
        ("Snes9x", "snes"): None,
        ("FinalBurn Neo", "fbneo"): None,
        ("MAME", "fbneo"): None,
    },
    "1:1": {
        ("Gambatte", "gb"): "gb.cfg",
        ("Gambatte", "gbc"): "gbc.cfg",
        ("mGBA", "gba"): "GBA_V.cfg",
        ("FCEUmm", "nes"): None,
        ("Nestopia", "nes"): None,
        ("Snes9x", "snes"): None,
        ("FinalBurn Neo", "fbneo"): None,
        ("MAME", "fbneo"): None,
    },
}

# Per-aspect viewport overrides matching each bezel cutout at native panel resolution:
# - 4:3 (640x480), 3:2 (720x480), 1:1 (720x720)
ASPECT_VIEWPORTS = {
    "4:3": {
        "gb.cfg": (80, 24, 480, 432),
        "gbc.cfg": (80, 24, 480, 432),
        "FC.cfg": (46, 0, 548, 480),
        "SFC.cfg": (46, 0, 548, 480),
        "DGQ_Arcade_V.cfg": (140, 0, 360, 480),
    },
    "3:2": {
        "gb.cfg": (120, 24, 480, 432),
        "gbc.cfg": (120, 24, 480, 432),
    },
    "1:1": {
        "gb.cfg": (90, 117, 540, 486),
        "gbc.cfg": (90, 117, 540, 486),
    },
}

VIDEO_FILTER_DIR = "/data/user/0/com.retroarch.aarch64/filters/video"

# Per-core/platform lightweight CPU video filters bundled in ra-share-lite.tar.gz
PLATFORM_VIDEO_FILTERS = {
    ("Gambatte", "gb"): "Gameboy3x_DMG.filt",
    ("Gambatte", "gbc"): "Dot_Matrix_3x.filt",
    ("mGBA", "gba"): "Grid2x.filt",
    ("FCEUmm", "nes"): "Scanline2x.filt",
    ("Nestopia", "nes"): "Scanline2x.filt",
    ("Snes9x", "snes"): "Scanline2x.filt",
    ("Genesis Plus GX", "md"): "Scanline2x.filt",
    ("PicoDrive", "md"): "Scanline2x.filt",
    ("FinalBurn Neo", "fbneo"): "Scanline2x.filt",
    ("MAME", "fbneo"): "Scanline2x.filt",
    ("Beetle PCE", "pce"): "Scanline2x.filt",
}


def _pad_rgba_png(src: Path, dst: Path, target_aspect: str) -> None:
    """Pad a 4:3 RGBA PNG with opaque black borders to match 3:2 or 1:1 screen aspect."""
    if target_aspect == "4:3":
        shutil.copy2(src, dst)
        return
    data = src.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    pos = 8
    idat = bytearray()
    w = h = bd = ct = 0
    while pos < len(data):
        length, ctype = struct.unpack(">I4s", data[pos : pos + 8])
        chunk = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            w, h, bd, ct = struct.unpack(">IIBB", chunk[:10])
        elif ctype == b"IDAT":
            idat.extend(chunk)
        elif ctype == b"IEND":
            break
    assert bd == 8 and ct == 6, f"Expected 8-bit RGBA PNG: {src}"
    raw = zlib.decompress(bytes(idat))
    stride = w * 4
    recon = bytearray(h * stride)
    for y in range(h):
        ft = raw[y * (stride + 1)]
        row = raw[y * (stride + 1) + 1 : (y + 1) * (stride + 1)]
        out = y * stride
        for x in range(stride):
            a = recon[out + x - 4] if x >= 4 else 0
            b = recon[out - stride + x] if y > 0 else 0
            c = recon[out - stride + x - 4] if (y > 0 and x >= 4) else 0
            v = row[x]
            if ft == 1:
                v = (v + a) & 0xFF
            elif ft == 2:
                v = (v + b) & 0xFF
            elif ft == 3:
                v = (v + ((a + b) >> 1)) & 0xFF
            elif ft == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                v = (v + (a if (pa <= pb and pa <= pc) else (b if pb <= pc else c))) & 0xFF
            recon[out + x] = v

    if target_aspect == "3:2":
        new_w, new_h = (h * 3) // 2, h
    elif target_aspect == "1:1":
        new_w, new_h = w, w
    else:
        raise ValueError(f"Unsupported aspect: {target_aspect}")
    pad_x = (new_w - w) // 2
    pad_y = (new_h - h) // 2
    black_row = b"\x00\x00\x00\xff" * new_w
    left_pad = b"\x00\x00\x00\xff" * pad_x
    right_pad = b"\x00\x00\x00\xff" * (new_w - w - pad_x)

    out_scanlines = bytearray()
    for _ in range(pad_y):
        out_scanlines.append(0)
        out_scanlines.extend(black_row)
    for y in range(h):
        out_scanlines.append(0)
        out_scanlines.extend(left_pad)
        out_scanlines.extend(recon[y * stride : (y + 1) * stride])
        out_scanlines.extend(right_pad)
    for _ in range(new_h - h - pad_y):
        out_scanlines.append(0)
        out_scanlines.extend(black_row)

    def png_chunk(ctype: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + ctype + payload + struct.pack(">I", zlib.crc32(ctype + payload))

    ihdr = struct.pack(">IIBBBBB", new_w, new_h, 8, 6, 0, 0, 0)
    compressed = zlib.compress(bytes(out_scanlines), level=6)
    dst.write_bytes(b"\x89PNG\r\n\x1a\n" + png_chunk(b"IHDR", ihdr) + png_chunk(b"IDAT", compressed) + png_chunk(b"IEND", b""))


def build_androidapps_payload(stage: Path, *, with_ps2: bool) -> list[tuple[Path, str]]:
    """Build /media/0/ROMs/androidapps/*.app and gamelist.xml items."""
    apps_dir = stage / "ROMs" / "androidapps"
    apps_dir.mkdir(parents=True, exist_ok=True)
    gl_dir = stage / "ES-DE" / "gamelists" / "androidapps"
    gl_dir.mkdir(parents=True, exist_ok=True)

    items: list[tuple[Path, str]] = []
    xml_lines = ['<?xml version="1.0"?>', "<gameList>"]
    for filename, pkg, label, ps2_only in ANDROID_APPS:
        if ps2_only and not with_ps2:
            continue
        app_file = apps_dir / filename
        app_file.write_text(pkg + "\n", encoding="utf-8", newline="\n")
        items.append((app_file, f"/media/0/ROMs/androidapps/{filename}"))
        xml_lines.extend([
            "  <game>",
            f"    <path>./{xml_escape(filename)}</path>",
            f"    <name>{xml_escape(label)}</name>",
            "  </game>",
        ])
    xml_lines.append("</gameList>")
    gl_file = gl_dir / "gamelist.xml"
    gl_file.write_text("\n".join(xml_lines) + "\n", encoding="utf-8", newline="\n")
    items.append((gl_file, "/media/0/ES-DE/gamelists/androidapps/gamelist.xml"))
    return items


def build_overlay_payload(stage: Path, model: str) -> list[tuple[Path, str]]:
    """Build /media/0/RetroArch/overlays and core config overrides for the model."""
    aspect = MODEL_ASPECT[model]
    mapping = ASPECT_CORE_OVERLAYS[aspect]
    items: list[tuple[Path, str]] = []

    ov_dst = stage / "RetroArch" / "overlays"
    ov_dst.mkdir(parents=True, exist_ok=True)
    needed_cfgs = {v for v in mapping.values() if v is not None}
    for cfg_name, png_name in OVERLAY_FILES:
        if cfg_name not in needed_cfgs:
            continue
        src_cfg = OVERLAY_SRC / cfg_name
        src_png = OVERLAY_SRC / png_name
        assert src_cfg.is_file() and src_png.is_file(), f"Missing overlay file: {src_cfg}"
        dst_cfg = ov_dst / cfg_name
        dst_png = ov_dst / png_name
        shutil.copy2(src_cfg, dst_cfg)
        _pad_rgba_png(src_png, dst_png, aspect)
        items.append((dst_cfg, f"/media/0/RetroArch/overlays/{cfg_name}"))
        items.append((dst_png, f"/media/0/RetroArch/overlays/{png_name}"))

    cfg_root = stage / "RetroArch" / "config"
    viewports = ASPECT_VIEWPORTS.get(aspect, {})
    all_keys = list(mapping.keys()) + [k for k in PLATFORM_VIDEO_FILTERS if k not in mapping]
    for key in all_keys:
        core_dir, plat_dir = key
        ov_cfg = mapping.get(key)
        cdir = cfg_root / core_dir
        cdir.mkdir(parents=True, exist_ok=True)
        cfile = cdir / f"{plat_dir}.cfg"
        if ov_cfg is None:
            lines = [
                'input_overlay_enable = "false"',
                'aspect_ratio_index = "22"',
                'video_scale_integer = "false"',
            ]
        else:
            lines = [
                'input_overlay_enable = "true"',
                f'input_overlay = "/storage/emulated/0/RetroArch/overlays/{ov_cfg}"',
                'input_overlay_opacity = "1.000000"',
                'input_overlay_auto_scale = "false"',
                'input_overlay_auto_rotate = "false"',
                'video_scale_integer = "false"',
            ]
            vp = viewports.get(ov_cfg)
            if vp is not None:
                vx, vy, vw, vh = vp
                lines.extend([
                    'aspect_ratio_index = "23"',
                    f'custom_viewport_x = "{vx}"',
                    f'custom_viewport_y = "{vy}"',
                    f'custom_viewport_width = "{vw}"',
                    f'custom_viewport_height = "{vh}"',
                ])
            else:
                lines.append('aspect_ratio_index = "22"')
        vfilt = PLATFORM_VIDEO_FILTERS.get(key)
        if vfilt:
            lines.append(f'video_filter = "{VIDEO_FILTER_DIR}/{vfilt}"')
        cfile.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
        items.append((cfile, f"/media/0/RetroArch/config/{core_dir}/{plat_dir}.cfg"))
    return items


def build_theme_payload(stage: Path, es_settings_text: str) -> list[tuple[Path, str]]:
    """Restore lightweight retromega-revisited-es-de theme so 1GB H700 boots without OOM crash."""
    txt = es_settings_text
    txt = re.sub(r'<string name="Theme" value="[^"]*" />', '<string name="Theme" value="retromega-revisited-es-de" />', txt)
    txt = re.sub(r'<string name="ThemeColorScheme" value="[^"]*" />', '<string name="ThemeColorScheme" value="light-default" />', txt)
    txt = re.sub(r'<string name="ThemeVariant" value="[^"]*" />', '<string name="ThemeVariant" value="gamelist-metadata-off-boxart" />', txt)
    txt = re.sub(r'<string name="ThemeAspectRatio" value="[^"]*" />', '<string name="ThemeAspectRatio" value="automatic" />', txt)
    txt = re.sub(r'<bool name="DebugSkipMissingThemeFiles" value="[^"]*" />', '<bool name="DebugSkipMissingThemeFiles" value="true" />', txt)
    settings_dst = stage / "ES-DE" / "settings" / "es_settings.xml"
    settings_dst.parent.mkdir(parents=True, exist_ok=True)
    settings_dst.write_bytes(txt.encode("utf-8"))
    return [(settings_dst, "/media/0/ES-DE/settings/es_settings.xml")]


def build_sd_debugfs_commands(ext4_path: Path, items: list[tuple[Path, str]], media_ctx: Path) -> list[str]:
    """Build debugfs commands to write /media/0/* files with Android media_rw uid/gid/SELinux."""
    Ext4Reader = m.reader_class()
    cmds: list[str] = []
    created_dirs: set[str] = set()
    ctx_cyg = m.to_cyg(media_ctx)

    with ext4_path.open("rb") as f:
        ur = Ext4Reader(f, 0)

        def ensure_dir(rdir: str) -> None:
            parts = [p for p in rdir.split("/") if p]
            cur = ""
            for p in parts:
                cur += "/" + p
                if cur in created_dirs:
                    continue
                created_dirs.add(cur)
                if m.find_ino(ur, cur) is None:
                    parent = cur.rsplit("/", 1)[0] or "/"
                    cmds.extend([
                        f'cd "{parent}"',
                        f'mkdir "{p}"',
                        f'sif "{p}" mode 040775',
                        f'sif "{p}" uid 1023',
                        f'sif "{p}" gid 1023',
                        f'ea_set -f "{ctx_cyg}" "{p}" security.selinux',
                    ])

        for src, dst in items:
            parent, fname = dst.rsplit("/", 1)
            ensure_dir(parent)
            cmds.append(f'cd "{parent}"')
            if m.find_ino(ur, dst) is not None:
                cmds.append(f'rm "{fname}"')
            cmds.extend([
                f'write "{m.to_cyg(src)}" "{fname}"',
                f'sif "{fname}" mode 0100664',
                f'sif "{fname}" uid 1023',
                f'sif "{fname}" gid 1023',
                f'ea_set -f "{ctx_cyg}" "{fname}" security.selinux',
            ])
    return cmds


TESTED_HIGH_ASSETS = SYSTEM_DIR / "frontend-hooks" / "emulator-configs"
PPSSPP_CONTROLS_TAR = RESOURCES_DIR / "ppsspp" / "ppsspp-share-input.tar.xz"
PS2_BIOS_TAR_SRC = RESOURCES_DIR / "ps2" / "ps2-bios.tar.gz"


def build_high_platform_assets_payload(stage_dir: Path) -> list[tuple[Path, str]]:
    """Stage Switch prod.keys/firmware, PS2 BIOS, Dolphin configs, and Japanese PPSSPP layout."""
    import tarfile

    stage = stage_dir / "high_assets"
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True, exist_ok=True)
    items: list[tuple[Path, str]] = []

    if TESTED_HIGH_ASSETS.is_dir():
        eden_base = "/media/0/Android/data/dev.legacy.eden_emulator/files"
        for src, dst in (
            (TESTED_HIGH_ASSETS / "eden" / "keys" / "prod.keys", f"{eden_base}/keys/prod.keys"),
            (TESTED_HIGH_ASSETS / "eden" / "config" / "config.ini", f"{eden_base}/config/config.ini"),
        ):
            if src.is_file():
                items.append((src, dst))
        reg_dir = TESTED_HIGH_ASSETS / "eden" / "registered"
        if reg_dir.is_dir():
            for nca in sorted(reg_dir.glob("*.nca")):
                items.append((nca, f"{eden_base}/nand/system/Contents/registered/{nca.name}"))

        dolphin_base = "/media/0/Android/data/org.dolphinemu.mmjr/files"
        dolphin_vbi = "/media/0/mmjr2-vbi"
        for src, dst in (
            (TESTED_HIGH_ASSETS / "dolphin" / "Dolphin.ini", f"{dolphin_base}/Config/Dolphin.ini"),
            (TESTED_HIGH_ASSETS / "dolphin" / "GFX.ini", f"{dolphin_base}/Config/GFX.ini"),
            (TESTED_HIGH_ASSETS / "dolphin" / "WiimoteNew.ini", f"{dolphin_base}/Config/WiimoteNew.ini"),
            (TESTED_HIGH_ASSETS / "dolphin" / "RSFJ99.ini", f"{dolphin_base}/GameSettings/RSFJ99.ini"),
            (TESTED_HIGH_ASSETS / "dolphin" / "Dolphin.ini", f"{dolphin_vbi}/Config/Dolphin.ini"),
            (TESTED_HIGH_ASSETS / "dolphin" / "GFX.ini", f"{dolphin_vbi}/Config/GFX.ini"),
            (TESTED_HIGH_ASSETS / "dolphin" / "WiimoteNew.ini", f"{dolphin_vbi}/Config/WiimoteNew.ini"),
            (TESTED_HIGH_ASSETS / "dolphin" / "RSFJ99.ini", f"{dolphin_vbi}/GameSettings/RSFJ99.ini"),
        ):
            if src.is_file():
                items.append((src, dst))

        psp_ini = TESTED_HIGH_ASSETS / "ppsspp" / "ppsspp.ini"
        if psp_ini.is_file():
            items.append((psp_ini, "/media/0/PSP/SYSTEM/ppsspp.ini"))

        az_ini = TESTED_HIGH_ASSETS / "azahar" / "config.ini"
        if az_ini.is_file():
            items.append((az_ini, "/media/0/Azahar/config/config.ini"))
            items.append((az_ini, "/media/0/Android/data/io.github.rfandango.azahar/files/config/config.ini"))

    if PPSSPP_CONTROLS_TAR.is_file():
        psp_ctrl_stage = stage / "psp_ctrl"
        psp_ctrl_stage.mkdir(parents=True, exist_ok=True)
        with tarfile.open(PPSSPP_CONTROLS_TAR, "r:xz") as tf:
            tf.extract("sdcard/PSP/SYSTEM/controls.ini", psp_ctrl_stage)
        ctrl_ini = psp_ctrl_stage / "sdcard" / "PSP" / "SYSTEM" / "controls.ini"
        if ctrl_ini.is_file():
            items.append((ctrl_ini, "/media/0/PSP/SYSTEM/controls.ini"))

    if PS2_BIOS_TAR_SRC.is_file():
        bios_stage = stage / "ps2_bios"
        bios_stage.mkdir(parents=True, exist_ok=True)
        with tarfile.open(PS2_BIOS_TAR_SRC, "r:gz") as btf:
            for member in btf.getmembers():
                if member.isfile() and member.name.startswith("./files/bios/"):
                    data = btf.extractfile(member).read()
                    bname = Path(member.name).name
                    dst_file = bios_stage / bname
                    dst_file.write_bytes(data)
                    items.append((dst_file, f"/media/0/Android/data/com.armsx2.nightly/files/bios/{bname}"))

    return items


def build_ps2_bios_tar(out_tar: Path) -> Path | None:
    """Build ps2-bios.tar.gz containing data/data/com.armsx2.nightly/files/bios/* for first-boot extract."""
    import io
    import tarfile

    if not PS2_BIOS_TAR_SRC.is_file():
        return None
    out_tar.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(PS2_BIOS_TAR_SRC, "r:gz") as src_tf, tarfile.open(out_tar, "w:gz") as dst_tf:
        for member in src_tf.getmembers():
            if member.isfile() and member.name.startswith("./files/bios/"):
                data = src_tf.extractfile(member).read()
                info = tarfile.TarInfo(f"data/data/com.armsx2.nightly/files/bios/{Path(member.name).name}")
                info.size = len(data)
                info.mode = 0o600
                dst_tf.addfile(info, io.BytesIO(data))
    return out_tar


ARCADE_CN_TITLES: dict[str, str] = {
    "captcomm.zip": "名将",
    "dino.zip": "恐龙快打",
    "ffight.zip": "快打旋风",
    "knightsc.zip": "圆桌骑士",
    "kof97.zip": "拳皇97",
    "kof98.zip": "拳皇98",
    "kov.zip": "三国战纪",
    "kov2.zip": "三国战纪2",
    "kov3.zip": "三国战纪3",
    "kovplus.zip": "三国战纪 风云再起",
    "kovsh.zip": "三国战纪 乱世枭雄",
    "mslug.zip": "合金弹头",
    "mslug2.zip": "合金弹头2",
    "mslug3.zip": "合金弹头3",
    "olds.zip": "西游释厄传Super",
    "orleg2.zip": "西游释厄传2",
    "punisher.zip": "惩罚者",
    "sengoku.zip": "战国传承",
    "sengoku2.zip": "战国传承2",
    "sengoku3.zip": "战国传承2001",
    "wof.zip": "三国志2 赤壁之战",
}

SWITCH_COVER = RESOURCES_DIR / "media" / "switch" / "cover.jpg"
WII_MEDIA_DIR = RESOURCES_DIR / "media" / "wii"


def stage_switch_wii_media(plat: str, rom_filename: str, sd_items: list[tuple[Path, str]]) -> int:
    """Append Switch/Wii cover, marquee, and video media to sd_items; return 1 if cover added."""
    stem = Path(rom_filename).stem
    if plat == "switch" and SWITCH_COVER.is_file():
        sd_items.append((SWITCH_COVER, f"/media/0/ES-DE/downloaded_media/switch/covers/{stem}{SWITCH_COVER.suffix}"))
        return 1
    if plat == "wii" and WII_MEDIA_DIR.is_dir():
        added_cover = 0
        for local_name, kind in (("boxFront.jpg", "covers"), ("logo.png", "marquees"), ("video.mp4", "videos")):
            local_media = WII_MEDIA_DIR / local_name
            if local_media.is_file():
                sd_items.append((local_media, f"/media/0/ES-DE/downloaded_media/wii/{kind}/{stem}{local_media.suffix}"))
                if kind == "covers":
                    added_cover = 1
        return added_cover
    return 0
