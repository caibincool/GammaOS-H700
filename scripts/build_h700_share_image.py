"""构建 GammaOS H700 分享版镜像和 ZIP，保留输入底座。

Share-edition differences vs Self-Use:
- Does NOT include FreeDeck (removes freedeck-coffee, freedeck-home, freedeck-profile,
  freedeck-appdata, and /media/0/Freedeck).
- Installs scripts/assets/Home.apk (/preinstall/Home.apk, package local.gamma.freedeckhome)
  so users who later install FreeDeck APK themselves can run FreeDeck Home to set
  FreeDeck as default launcher.
- Keeps Daijishou enabled and set as the default Home launcher out of the box.
- Removes demo/showcase ROMs under /media/0/ROMs/*.
- Preserves RetroArch G v1.22.2, ARMSX2 (when present), PPSSPP, 512MB swap, 1GB RAM
  optimizations, and H700 keylayout.
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import io
import json
import msvcrt
import os
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import xml.etree.ElementTree as ET
import xml.sax.saxutils as xml_esc
import zipfile
import zlib
from collections.abc import Callable, Iterator
from pathlib import Path

from build_h700_repaired_images import reader_class
from build_share_armsx2_apk import build_share_armsx2
from deploy_h700_bootfix import check_gpt
from fix_h700_boot_and_su_stub import (
    CHUNK,
    CYG_BIN,
    DEBUGFS,
    E2FSCK,
    dump_sparse_slice,
    find_ino,
    NEW_GROW_SH,
    run_tool,
    to_cyg,
)
from gammaos_share_profile import is_demo_rom
from h700_bluetooth import build_bt_vendor_debugfs_cmds, enable_bluetooth_in_ramdisk
from h700_boot_selector import model_cmdline, uses_uboot_selector
from h700_common import is_with_stick_model
from h700_esde_handoff import configure_esde_handoff
from h700_gamma_apps import build_gamma_apps_vendor_debugfs_cmds, patch_gamma_apps_init_sh
from h700_grow_userdata import apply_grow_userdata_ramdisk, optimize_setup_swap
from h700_image_shrink import shrink_userdata_image
from h700_magisk import apply_magisk_ramdisk, patch_magisk_init_sh
from bundled_emulators import PPSSPP_OPENGL, with_h700_emulators
from initial_media_volume import with_initial_media_volume
from h700_power_opt import build_power_opt_vendor_debugfs_cmds
from h700_share_input import (
    ESDE_SETTINGS, ESDE_SORTING, MODULE_PATH, PSP_PRESET, apply_native_input,
    configure_first_boot, esde_settings, esde_sorting, native_input, ppsspp_preset, profile_for,
)
from h700_share_ra_assets import (
    FIRMWARE_ARCHIVE, build_ra_firmware_archive, patch_esde_arcade_games,
    patch_esde_arcade_systems,
)
from integrate_freedeck_h700 import (
    BOOT_OFF,
    BOOT_SIZE,
    UD_OFF,
    VEN_OFF,
    VEN_SIZE,
    add_debugfs_file,
    build_ra_presets_tar,
    d2,
    encode_preferences_pb,
)
from integrate_h700_ps2_opt import build_armsx2_appdata_tar

from h700_paths import OUTPUT_DIR, RESOURCES_DIR, ROOT, WORK_DIR, base_image_dir, find_tool

BAK_DIR = OUTPUT_DIR / "Bak"
ESDE_STAGE_DIR = OUTPUT_DIR / "ES-DE"
SHARE_IMAGE_DIR = base_image_dir("esde")
WORK = WORK_DIR / "h700-share-integration"
HOME_APK = OUTPUT_DIR / "apps" / "Home.apk"
MT_APK = RESOURCES_DIR / "apps" / "MT-Manager.apk"
PINYIN_APK = OUTPUT_DIR / "apps" / "H700-Pinyin-Android13.apk"
ESDE_APK = RESOURCES_DIR / "frontends" / "ES-DE.apk"
ESDE_SD_TAR = RESOURCES_DIR / "frontends" / "sdcard_data_ES-DE_backup.tar.gz"
ESDE_THEME = "retromega-revisited-es-de"
PS2_SRC_DIR = RESOURCES_DIR / "roms" / "ps2"
PS2_ROMS = ()
PS2_TITLES = {}

PSP_SRC_DIR = RESOURCES_DIR / "roms" / "psp"
PSP_INCLUDED = set()
SWITCH_ROM = RESOURCES_DIR / "roms" / "switch" / "game.xci"
WII_ROM = RESOURCES_DIR / "roms" / "wii" / "game.wbfs"
PSP_USERDATA_SIZE = 17 * 1024**3
RESIZE2FS = find_tool("E2FSPROGS_RESIZE2FS", "resize2fs.exe" if os.name == "nt" else "resize2fs", CYG_BIN)
RA_SETUP_SCRIPT = Path(__file__).with_name("share_retroarch_setup.sh")
RA_SHARE_LITE = "ra-share-lite.tar.gz"
ZERO_CHUNK = bytes(CHUNK)


def build_ra_share_lite_tar(src_img: Path, dst_tar: Path) -> Path:
    """Build a trimmed RetroArch base archive without unused cores, shaders, RDBs, or touch overlays."""
    cached = WORK / RA_SHARE_LITE
    if cached.exists() and cached.stat().st_size > 1024 * 1024:
        if dst_tar.resolve() != cached.resolve():
            shutil.copy2(cached, dst_tar)
        return dst_tar

    Ext4Reader = reader_class()
    sys_off = find_sys_offset(src_img)
    with src_img.open("rb") as f:
        sr = Ext4Reader(f, sys_off)
        ino = find_ino(sr, "/system/etc/retroarch.tar.xz")
        assert ino is not None, f"Missing /system/etc/retroarch.tar.xz in {src_img}"
        ra_xz = read_ext4_file(f, sys_off, sr, ino)

    keep_prefixes = (
        "data/data/com.retroarch.aarch64/assets/ozone",
        "data/data/com.retroarch.aarch64/assets/xmb/monochrome",
        "data/data/com.retroarch.aarch64/assets/pkg",
        "data/data/com.retroarch.aarch64/assets/menu_widgets",
        "data/data/com.retroarch.aarch64/assets/wallpapers",
        "data/data/com.retroarch.aarch64/autoconfig",
        "data/data/com.retroarch.aarch64/info",
        "data/data/com.retroarch.aarch64/filters",
        "sdcard/Android/data/com.retroarch.aarch64/files/retroarch.cfg",
    )

    def wanted(member_name: str) -> bool:
        n = member_name.rstrip("/")
        if n in (
            "data", "data/data", "data/data/com.retroarch.aarch64",
            "data/data/com.retroarch.aarch64/assets",
            "sdcard", "sdcard/Android", "sdcard/Android/data",
            "sdcard/Android/data/com.retroarch.aarch64",
            "sdcard/Android/data/com.retroarch.aarch64/files",
        ):
            return True
        if any(n == p or n.startswith(p + "/") for p in keep_prefixes):
            return True
        if n == "sdcard/RetroArch/system" or n.startswith("sdcard/RetroArch/system/"):
            return not (n == "sdcard/RetroArch/system/PPSSPP" or n.startswith("sdcard/RetroArch/system/PPSSPP/"))
        return False

    tmp = dst_tar.with_suffix(".tar.gz.tmp")
    tmp.parent.mkdir(parents=True, exist_ok=True)
    ozone_icons_prefix = "data/data/com.retroarch.aarch64/assets/ozone/png/icons/"
    xmb_png_prefix = "data/data/com.retroarch.aarch64/assets/xmb/monochrome/png/"
    has_xmb_png = False
    ozone_icons: list[tuple[tarfile.TarInfo, bytes]] = []
    with tarfile.open(fileobj=io.BytesIO(ra_xz)) as src_tar, tarfile.open(tmp, "w:gz", compresslevel=6) as out_tar:
        for mem in src_tar:
            if not wanted(mem.name):
                continue
            if mem.name.startswith(xmb_png_prefix):
                has_xmb_png = True
            fileobj = src_tar.extractfile(mem) if mem.isreg() else None
            if mem.isreg() and mem.name.startswith(ozone_icons_prefix) and fileobj is not None:
                data = fileobj.read()
                ozone_icons.append((mem, data))
                out_tar.addfile(mem, io.BytesIO(data))
            else:
                out_tar.addfile(mem, fileobj)
        if not has_xmb_png and ozone_icons:
            for dpath in (
                "data/data/com.retroarch.aarch64/assets/xmb",
                "data/data/com.retroarch.aarch64/assets/xmb/monochrome",
                "data/data/com.retroarch.aarch64/assets/xmb/monochrome/png",
            ):
                dinfo = tarfile.TarInfo(dpath)
                dinfo.type = tarfile.DIRTYPE
                dinfo.mode = 0o755
                out_tar.addfile(dinfo)
            for src_mem, data in ozone_icons:
                clone = tarfile.TarInfo(xmb_png_prefix + src_mem.name[len(ozone_icons_prefix):])
                clone.size = len(data)
                clone.mode = src_mem.mode
                clone.mtime = src_mem.mtime
                out_tar.addfile(clone, io.BytesIO(data))
    os.replace(tmp, dst_tar)
    if dst_tar.resolve() != cached.resolve():
        cached.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(dst_tar, cached)
    return dst_tar


def has_extended_roms(image_name: str) -> bool:
    return is_with_stick_model(image_name)


def set_sparse(handle) -> None:
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    ioctl = api.DeviceIoControl
    ioctl.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.POINTER(ctypes.c_ulong),
        ctypes.c_void_p,
    ]
    ioctl.restype = ctypes.c_int
    returned = ctypes.c_ulong()
    if not ioctl(
        msvcrt.get_osfhandle(handle.fileno()),
        0x900C4,
        None,
        0,
        None,
        0,
        ctypes.byref(returned),
        None,
    ):
        raise ctypes.WinError(ctypes.get_last_error())


def copy_sparse_image(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(".img.tmp")
    if tmp.exists():
        tmp.unlink()
    total = src.stat().st_size
    with src.open("rb") as fin, tmp.open("wb") as fout:
        set_sparse(fout)
        fout.seek(total - 1)
        fout.write(b"\x00")
        fout.seek(0)
        offset = 0
        while True:
            buf = fin.read(CHUNK)
            if not buf:
                break
            if buf != ZERO_CHUNK[: len(buf)]:
                fout.seek(offset)
                fout.write(buf)
            offset += len(buf)
    os.replace(tmp, dst)


def write_slice_sparse(img: Path, off: int, slice_file: Path) -> None:
    with img.open("r+b") as dst, slice_file.open("rb") as src:
        offset = off
        while buf := src.read(CHUNK):
            dst.seek(offset)
            if dst.read(len(buf)) != buf:
                dst.seek(offset)
                dst.write(buf)
            offset += len(buf)


def transform_init_sh_for_share(txt: str, *, with_ps2: bool = False) -> str:
    txt = txt.replace(
        "# 离线、可重试初始化：FreeDeck Coffee 1.7.7 + FreeDeck Home + RetroArch G v1.22.2 + 1 GB 内存优化。",
        "# 离线、可重试初始化（分享版）：ES-DE + Home.apk（可选切换 FreeDeck）+ RetroArch G v1.22.2 + 1 GB 内存优化。",
    )
    txt = txt.replace(
        "# 离线、可重试初始化（分享版）：Daijishou 默认桌面 + Home.apk（可选切换 FreeDeck）+ RetroArch G v1.22.2 + 1 GB 内存优化。",
        "# 离线、可重试初始化（分享版）：ES-DE + Home.apk（可选切换 FreeDeck）+ RetroArch G v1.22.2 + 1 GB 内存优化。",
    )
    txt = txt.replace("com.freedeck.android local.gamma.freedeckhome", "org.es_de.frontend local.gamma.freedeckhome")
    if "org.es_de.frontend local.gamma.freedeckhome" not in txt:
        txt = txt.replace("local.gamma.freedeckhome com.magneticchen.daijishou", "org.es_de.frontend local.gamma.freedeckhome com.magneticchen.daijishou")
    txt = txt.replace(
        '        installed "$VERIFY_PKG" || return 1',
        '        if [ "$VERIFY_PKG" = "org.es_de.frontend" ] && [ -f "$STATE/installed.org.es_de.frontend" ]; then continue; fi\n'
        '        installed "$VERIFY_PKG" || return 1',
        1,
    )

    share_block = (
        "# 2. 安装分享版 ES-DE 与 Home.apk（首次安装后支持手动卸载 ES-DE 且重启不恢复；可运行 Home 切换默认桌面）\n"
        'if [ ! -f "$STATE/installed.org.es_de.frontend" ]; then\n'
        '    install_single org.es_de.frontend "$PRE/ES-DE.apk"\n'
        "    am force-stop org.es_de.frontend || true\n"
        "    appops set org.es_de.frontend MANAGE_EXTERNAL_STORAGE allow || true\n"
        "    pm grant org.es_de.frontend android.permission.READ_EXTERNAL_STORAGE || true\n"
        "    pm grant org.es_de.frontend android.permission.WRITE_EXTERNAL_STORAGE || true\n"
        '    merge_config org.es_de.frontend "$PRE/esde-appdata.tar.gz"\n'
        '    touch "$STATE/installed.org.es_de.frontend"\n'
        "fi\n"
        'install_single local.gamma.freedeckhome "$PRE/Home.apk"\n'
        "status '分享版 ES-DE 与基础环境已就绪，正在安装模拟器与系统优化'"
    )
    fd_block_start = "# 2. 安装 FreeDeck Coffee 1.7.7 与 FreeDeck Home，并写入 DataStore/SharedPreferences 与离线封面索引（暂不启动）"
    fd_block_end = "status 'FreeDeck 配置与封面已就绪，正在安装模拟器与系统优化'"
    if fd_block_start in txt and fd_block_end in txt:
        pre, rest = txt.split(fd_block_start, 1)
        _, post = rest.split(fd_block_end, 1)
        txt = pre + share_block + post
    else:
        old_share_s = "# 2. 安装分享版 Home.apk（玩家自行安装 FreeDeck 后可运行设为默认桌面；不预装 FreeDeck）"
        old_share_e = "status '分享版基础环境已就绪，正在安装模拟器与系统优化'"
        if old_share_s in txt and old_share_e in txt:
            pre, rest = txt.split(old_share_s, 1)
            _, post = rest.split(old_share_e, 1)
            txt = pre + share_block + post

    txt = txt.replace(
        "for MDIR in /data/media/0/ROMs /data/media/0/Freedeck; do",
        "for MDIR in /data/media/0/ROMs /data/media/0/ES-DE; do",
    )
    txt = txt.replace(
        "for MDIR in /data/media/0/ROMs /data/media/0/Daijisho; do",
        "for MDIR in /data/media/0/ROMs /data/media/0/ES-DE; do",
    )

    if 'ra_cores.done' not in txt:
        ra_anchor = 'appops set com.retroarch.aarch64 MANAGE_EXTERNAL_STORAGE allow || true'
        if ra_anchor in txt:
            txt = txt.replace(
                ra_anchor,
                ra_anchor + '\n\nif [ ! -f "$STATE/ra_cores.done" ] && [ -f "$PRE/RetroArch_G_v1.22.2.apk" ]; then\n'
                '    mkdir -p /data/user/0/com.retroarch.aarch64/cores "$STAGE/ra_cores"\n'
                '    unzip -qo "$PRE/RetroArch_G_v1.22.2.apk" \'assets/cores/*.so\' -d "$STAGE/ra_cores" || true\n'
                '    if [ -d "$STAGE/ra_cores/assets/cores" ]; then\n'
                '        cp -f "$STAGE/ra_cores/assets/cores"/*.so /data/user/0/com.retroarch.aarch64/cores/ || true\n'
                '        chmod 755 /data/user/0/com.retroarch.aarch64/cores/*.so || true\n'
                '        RA_OWNER=$(stat -c \'%u:%g\' /data/user/0/com.retroarch.aarch64 2>/dev/null || echo \'\')\n'
                '        [ -n "$RA_OWNER" ] && chown -R "$RA_OWNER" /data/user/0/com.retroarch.aarch64/cores || true\n'
                '        restorecon -RF /data/user/0/com.retroarch.aarch64/cores || true\n'
                '    fi\n'
                '    touch "$STATE/ra_cores.done"\n'
                'fi',
                1,
            )

    has_h700_release = "/system/etc/h700-release/config/apply.sh" in txt
    if with_ps2 and not has_h700_release and "com.armsx2.nightly" not in txt:
        txt = txt.replace(
            "        com.dsemu.drastic com.retroarch.aarch64 com.gammaos.displayloading \\\n",
            "        com.dsemu.drastic com.retroarch.aarch64 com.armsx2.nightly com.gammaos.displayloading \\\n",
        )
        old_drastic = "install_single com.dsemu.drastic /system/etc/drastic_r2.6.0.4a.apk\nmerge_config com.dsemu.drastic /system/etc/drastic.tar.gz\n"
        new_drastic = old_drastic + (
            '\ninstall_single com.armsx2.nightly "$PRE/armsx2-nightly.apk"\n'
            "am force-stop com.armsx2.nightly || true\n"
            "appops set com.armsx2.nightly MANAGE_EXTERNAL_STORAGE allow || true\n"
            "pm grant com.armsx2.nightly android.permission.READ_EXTERNAL_STORAGE || true\n"
            "pm grant com.armsx2.nightly android.permission.WRITE_EXTERNAL_STORAGE || true\n"
            'merge_config com.armsx2.nightly "$PRE/armsx2-appdata.tar.gz"\n'
            "mkdir -p /data/media/0/ROMs/ps2\n"
            "chown 1023:1023 /data/media/0/ROMs/ps2 || true\n"
        )
        if old_drastic in txt:
            txt = txt.replace(old_drastic, new_drastic, 1)
        txt = txt.replace(
            "for PKG in org.ppsspp.ppsspp com.retroarch.aarch64; do",
            "for PKG in org.ppsspp.ppsspp com.retroarch.aarch64 com.armsx2.nightly; do",
        )
    if not with_ps2:
        txt = txt.replace(
            "com.dsemu.drastic com.retroarch.aarch64 com.armsx2.nightly com.gammaos.displayloading",
            "com.dsemu.drastic com.retroarch.aarch64 com.gammaos.displayloading", 1,
        ).replace(
            "for PKG in org.ppsspp.ppsspp com.retroarch.aarch64 com.armsx2.nightly; do",
            "for PKG in org.ppsspp.ppsspp com.retroarch.aarch64; do", 1,
        )
        txt = re.sub(
            r'(?m)^install_single com\.armsx2\.nightly [^\n]+\n.*?^merge_config com\.armsx2\.nightly [^\n]+\n'
            r'(?:mkdir -p /data/media/0/ROMs/ps2\n)?(?:chown 1023:1023 /data/media/0/ROMs/ps2 [^\n]+\n)?',
            "", txt, count=1, flags=re.S,
        )

    if with_ps2 and has_h700_release and 'ps2_bios.done' not in txt:
        ps2_bios_snippet = (
            'if [ -f "$PRE/ps2-bios.tar.gz" ] && [ ! -f "$STATE/ps2_bios.done" ] && [ -d /data/user/0/com.armsx2.nightly ]; then\n'
            '    mkdir -p "$STAGE/ps2_bios" /data/user/0/com.armsx2.nightly/files/bios\n'
            '    tar -xzf "$PRE/ps2-bios.tar.gz" -C "$STAGE/ps2_bios" || true\n'
            '    if [ -d "$STAGE/ps2_bios/data/data/com.armsx2.nightly/files/bios" ]; then\n'
            '        cp -af "$STAGE/ps2_bios/data/data/com.armsx2.nightly/files/bios/." /data/user/0/com.armsx2.nightly/files/bios/ || true\n'
            '        PS2_OWNER=$(stat -c \'%u:%g\' /data/user/0/com.armsx2.nightly 2>/dev/null || echo \'\')\n'
            '        [ -n "$PS2_OWNER" ] && chown -R "$PS2_OWNER" /data/user/0/com.armsx2.nightly/files || true\n'
            '        restorecon -RF /data/user/0/com.armsx2.nightly/files || true\n'
            '    fi\n'
            '    touch "$STATE/ps2_bios.done"\n'
            'fi\n'
        )
        txt = txt.replace('mkdir -p /data/setupcompleted', ps2_bios_snippet + 'mkdir -p /data/setupcompleted', 1)

    if not has_h700_release and 'com.h700.input.pinyin' not in txt:
        pinyin_snippet = (
            'if [ -f "$PRE/H700-Pinyin-Android13.apk" ] && [ ! -f "$STATE/pinyin_ime.done" ]; then\n'
            '    pm install --user 0 -r "$PRE/H700-Pinyin-Android13.apk" || true\n'
            '    for _ in $(seq 1 15); do\n'
            '        ime list -a -s 2>/dev/null | grep -q "^com\\.h700\\.input\\.pinyin/" && break\n'
            '        sleep 1\n'
            '    done\n'
            '    ime enable --user 0 com.h700.input.pinyin/.PinyinService || true\n'
            '    ime set --user 0 com.h700.input.pinyin/.PinyinService || true\n'
            '    touch "$STATE/pinyin_ime.done"\n'
            'fi\n'
        )
        txt = txt.replace('mkdir -p /data/setupcompleted', pinyin_snippet + 'mkdir -p /data/setupcompleted', 1)

    if 'READ_MEDIA_IMAGES' not in txt:
        perms_snippet = (
            'for PKG in org.es_de.frontend com.retroarch.aarch64 org.ppsspp.ppsspp com.armsx2.nightly dev.legacy.eden_emulator org.dolphinemu.mmjr bin.mt.plus; do\n'
            '    pm grant --user 0 "$PKG" android.permission.READ_EXTERNAL_STORAGE 2>/dev/null || true\n'
            '    pm grant --user 0 "$PKG" android.permission.WRITE_EXTERNAL_STORAGE 2>/dev/null || true\n'
            '    pm grant --user 0 "$PKG" android.permission.READ_MEDIA_IMAGES 2>/dev/null || true\n'
            '    pm grant --user 0 "$PKG" android.permission.READ_MEDIA_VIDEO 2>/dev/null || true\n'
            '    pm grant --user 0 "$PKG" android.permission.READ_MEDIA_AUDIO 2>/dev/null || true\n'
            '    appops set "$PKG" LEGACY_STORAGE allow 2>/dev/null || true\n'
            '    appops set "$PKG" MANAGE_EXTERNAL_STORAGE allow 2>/dev/null || true\n'
            '    appops set --uid "$PKG" MANAGE_EXTERNAL_STORAGE allow 2>/dev/null || true\n'
            'done\n'
        )
        txt = txt.replace('mkdir -p /data/setupcompleted', perms_snippet + 'mkdir -p /data/setupcompleted', 1)

    if has_h700_release and 'PINYIN_IME=' not in txt:
        pinyin_wait_snippet = (
            'if installed com.h700.input.pinyin; then\n'
            '    for _ in $(seq 1 15); do\n'
            '        ime list -a -s 2>/dev/null | grep -q "^com\\.h700\\.input\\.pinyin/" && break\n'
            '        sleep 1\n'
            '    done\n'
            '    PINYIN_IME=$(ime list -a -s 2>/dev/null | grep "^com\\.h700\\.input\\.pinyin/" | head -n 1 || true)\n'
            '    if [ -n "$PINYIN_IME" ]; then\n'
            '        ime enable --user 0 "$PINYIN_IME" 2>/dev/null || true\n'
            '        ime set --user 0 "$PINYIN_IME" 2>/dev/null || true\n'
            '        rm -f "$STATE/pinyin-registration.pending"\n'
            '    fi\n'
            'fi\n'
        )
        txt = txt.replace('mkdir -p /data/setupcompleted', pinyin_wait_snippet + 'mkdir -p /data/setupcompleted', 1)

    if 'development_settings_enabled 1' not in txt:
        usb_snippet = (
            'settings put global development_settings_enabled 1 2>/dev/null || true\n'
            'settings put global adb_enabled 1 2>/dev/null || true\n'
            'setprop persist.sys.usb.config mtp,adb 2>/dev/null || true\n'
            'svc usb setFunctions mtp 2>/dev/null || true\n'
        )
        txt = txt.replace('mkdir -p /data/setupcompleted', usb_snippet + 'mkdir -p /data/setupcompleted', 1)

    if "fix_share_retroarch()" in txt:
        anchor = "# 在首次安装和已初始化的分享版上使用同一套 RetroArch 修复。"
        if anchor in txt:
            start = txt.index(anchor)
        elif "restore_share_ra_assets()" in txt:
            start = txt.index("restore_share_ra_assets()")
        else:
            start = txt.index("fix_share_retroarch()")
        end = txt.index('if [ -f "$STATE/complete" ]', start)
        txt = txt[:start] + RA_SETUP_SCRIPT.read_text(encoding="utf-8") + "\n" + txt[end:]
    else:
        checkpoint = 'if [ -f "$STATE/complete" ] && verify_packages && usable_home "$HOME_NOW"; then'
        assert txt.count(checkpoint) == 1
        txt = txt.replace(checkpoint, RA_SETUP_SCRIPT.read_text(encoding="utf-8") + "\n"
                          + checkpoint + "\n    fix_share_retroarch", 1)
        txt, count = re.subn(r'(?m)^if \[ ! -f "\$STATE/ra_base\.done" \].*?^fi\n\n', "", txt, flags=re.S)
        assert count <= 1
        txt, count = re.subn(r'(?m)^    RA_CFG=/sdcard/Android/data/com\.retroarch\.aarch64/files/retroarch\.cfg\n'
                             r'    if .*?^    fi\n', "", txt, flags=re.S)
        if count == 0:
            old_copy = "    cp -f /sdcard/RetroArch/retroarch.cfg /sdcard/Android/data/com.retroarch.aarch64/files/retroarch.cfg || fail 'Copy retroarch.cfg failed'\n"
            assert txt.count(old_copy) == 1
            txt = txt.replace(old_copy, "", 1)
        else:
            assert count == 1
        ra_done = '    touch "$STATE/ra_freedeck.done"\nfi'
        assert txt.count(ra_done) == 1
        txt = txt.replace(ra_done, ra_done + "\nfix_share_retroarch", 1)

    old_early = 'if [ -f "$STATE/complete" ] && verify_packages && usable_home "$HOME_NOW"; then\n'
    new_early = (
        'if [ -f "$STATE/complete" ] && verify_packages; then\n'
        '    if ! usable_home "$HOME_NOW" && installed org.es_de.frontend; then\n'
        '        cmd package set-home-activity --user 0 org.es_de.frontend/.MainActivityHomeApp || true\n'
        '    fi\n'
    )
    if old_early in txt:
        txt = txt.replace(old_early, new_early, 1)

    old_home_end = (
        "# 4. 全部安装与配置完成后，统一切换默认桌面为 FreeDeck 并拉起\n"
        "pm disable com.magneticchen.daijishou/.activities.BootstrapActivity || true\n"
        "pm disable-user --user 0 org.lineageos.setupwizard || true\n"
        "pm disable-user --user 0 com.android.tv.provision || true\n"
        "cmd package set-home-activity --user 0 local.gamma.freedeckhome/.HomeActivity || fail 'Unable to set FreeDeck Home'\n"
        "am force-stop com.magneticchen.daijishou || true"
    )
    old_daijisho_end = (
        "# 4. 全部安装与配置完成后，保持 Daijishou 为默认桌面并拉起\n"
        "pm enable com.magneticchen.daijishou/.activities.BootstrapActivity || true\n"
        "pm disable-user --user 0 org.lineageos.setupwizard || true\n"
        "pm disable-user --user 0 com.android.tv.provision || true\n"
        "cmd package set-home-activity --user 0 com.magneticchen.daijishou/.activities.BootstrapActivity || fail 'Unable to set Daijishou Home'"
    )
    new_home_end = (
        "# 4. 全部安装与配置完成后，统一切换默认桌面为 ES-DE (MainActivityHomeApp) 并拉起\n"
        "pm disable com.magneticchen.daijishou/.activities.BootstrapActivity || true\n"
        "pm disable-user --user 0 org.lineageos.setupwizard || true\n"
        "pm disable-user --user 0 com.android.tv.provision || true\n"
        "if installed org.es_de.frontend; then\n"
        "    cmd package set-home-activity --user 0 org.es_de.frontend/.MainActivityHomeApp || fail 'Unable to set ES-DE Home'\n"
        "else\n"
        "    cmd package set-home-activity --user 0 local.gamma.freedeckhome/.HomeActivity || true\n"
        "fi\n"
        "am force-stop com.magneticchen.daijishou || true"
    )
    old_share_home_end = (
        "# 4. 全部安装与配置完成后，统一切换默认桌面为 Home.apk（默认转发 ES-DE）并拉起\n"
        "pm disable com.magneticchen.daijishou/.activities.BootstrapActivity || true\n"
        "pm disable-user --user 0 org.lineageos.setupwizard || true\n"
        "pm disable-user --user 0 com.android.tv.provision || true\n"
        "cmd package set-home-activity --user 0 local.gamma.freedeckhome/.HomeActivity || fail 'Unable to set Share Home'\n"
        "am force-stop com.magneticchen.daijishou || true"
    )
    if old_home_end in txt:
        txt = txt.replace(old_home_end, new_home_end, 1)
    elif old_daijisho_end in txt:
        txt = txt.replace(old_daijisho_end, new_home_end, 1)
    elif old_share_home_end in txt:
        txt = txt.replace(old_share_home_end, new_home_end, 1)
    txt = txt.replace("status 'GammaOS + FreeDeck 初始化完成'", "status 'GammaOS 分享版 (ES-DE) 初始化完成'")
    txt = txt.replace(
        "    touch \"$STATE/config.$PKG.done\"\n}",
        "    rm -rf \"$DEST\"\n    touch \"$STATE/config.$PKG.done\"\n}",
        1,
    )
    txt = txt.replace(
        "    touch \"$STATE/fresh.com.magneticchen.daijishou\"\nfi",
        "    rm -rf \"$STAGE/launcher\"\n    touch \"$STATE/fresh.com.magneticchen.daijishou\"\nfi",
        1,
    )
    txt = txt.replace(
        "    touch \"$STATE/ra_cores.done\"\nfi",
        "    rm -rf \"$STAGE/ra_cores\"\n    touch \"$STATE/ra_cores.done\"\nfi",
        1,
    )
    txt = txt.replace('cp -f "$STAGE/ra_cores/assets/cores"/*.so', 'mv -f "$STAGE/ra_cores/assets/cores"/*.so')
    txt = txt.replace(
        "status '分享版 ES-DE 与基础环境已就绪，正在安装模拟器与系统优化'",
        "settings put global sys_storage_threshold_percentage 2 || true\n"
        "settings put global sys_storage_threshold_max_bytes 268435456 || true\n"
        "status '分享版 ES-DE 与基础环境已就绪，正在安装模拟器与系统优化'",
        1,
    )
    txt = txt.replace(
        '    echo "FAILED: $*"\n',
        '    echo "FAILED: $*"\n    status "初始化失败: $*"\n',
        1,
    )
    txt = txt.replace(
        "        if [ \"$AVAIL_KB\" -ge 786432 ]; then\n"
        "            dd if=/dev/zero of=/data/swapfile bs=1048576 count=512 &&\n"
        "                chmod 600 /data/swapfile &&\n"
        "                mkswap /data/swapfile &&\n"
        "                swapon /data/swapfile || true\n"
        "        fi",
        "        SWAP_MB=0\n"
        "        if [ \"$AVAIL_KB\" -ge 2621440 ]; then\n"
        "            SWAP_MB=2048\n"
        "        elif [ \"$AVAIL_KB\" -ge 1310720 ]; then\n"
        "            SWAP_MB=1024\n"
        "        fi\n"
        "        if [ \"$SWAP_MB\" -gt 0 ]; then\n"
        "            dd if=/dev/zero of=/data/swapfile bs=1048576 count=\"$SWAP_MB\" &&\n"
        "                chmod 600 /data/swapfile &&\n"
        "                mkswap /data/swapfile &&\n"
        "                swapon /data/swapfile || true\n"
        "        fi",
        1,
    )
    if "bin.mt.plus" not in txt:
        txt = txt.replace(
            "com.mixplorer com.flycast.emulator",
            "com.mixplorer bin.mt.plus com.flycast.emulator",
            1,
        )
        txt = txt.replace(
            "install_single com.mixplorer /system/etc/MiXplorer_v6.64.3-API29_B23090720.apk\n",
            "install_single com.mixplorer /system/etc/MiXplorer_v6.64.3-API29_B23090720.apk\n"
            'install_single bin.mt.plus "$PRE/mt-manager.apk"\n'
            "appops set bin.mt.plus MANAGE_EXTERNAL_STORAGE allow || true\n"
            "pm grant bin.mt.plus android.permission.READ_EXTERNAL_STORAGE || true\n"
            "pm grant bin.mt.plus android.permission.WRITE_EXTERNAL_STORAGE || true\n",
            1,
        )
    return txt


def ensure_share_boot_patches(txt: str, *, with_ps2: bool = False) -> str:
    has_h700_release = "/system/etc/h700-release/config/apply.sh" in txt
    if with_ps2 and has_h700_release and 'ps2_bios.done' not in txt:
        ps2_bios_snippet = (
            'if [ -f "$PRE/ps2-bios.tar.gz" ] && [ ! -f "$STATE/ps2_bios.done" ] && [ -d /data/user/0/com.armsx2.nightly ]; then\n'
            '    mkdir -p "$STAGE/ps2_bios" /data/user/0/com.armsx2.nightly/files/bios\n'
            '    tar -xzf "$PRE/ps2-bios.tar.gz" -C "$STAGE/ps2_bios" || true\n'
            '    if [ -d "$STAGE/ps2_bios/data/data/com.armsx2.nightly/files/bios" ]; then\n'
            '        cp -af "$STAGE/ps2_bios/data/data/com.armsx2.nightly/files/bios/." /data/user/0/com.armsx2.nightly/files/bios/ || true\n'
            '        PS2_OWNER=$(stat -c \'%u:%g\' /data/user/0/com.armsx2.nightly 2>/dev/null || echo \'\')\n'
            '        [ -n "$PS2_OWNER" ] && chown -R "$PS2_OWNER" /data/user/0/com.armsx2.nightly/files || true\n'
            '        restorecon -RF /data/user/0/com.armsx2.nightly/files || true\n'
            '    fi\n'
            '    touch "$STATE/ps2_bios.done"\n'
            'fi\n'
        )
        txt = txt.replace('mkdir -p /data/setupcompleted', ps2_bios_snippet + 'mkdir -p /data/setupcompleted', 1)

    if not has_h700_release and 'com.h700.input.pinyin' not in txt:
        pinyin_snippet = (
            'if [ -f "$PRE/H700-Pinyin-Android13.apk" ] && [ ! -f "$STATE/pinyin_ime.done" ]; then\n'
            '    pm install --user 0 -r "$PRE/H700-Pinyin-Android13.apk" || true\n'
            '    for _ in $(seq 1 15); do\n'
            '        ime list -a -s 2>/dev/null | grep -q "^com\\.h700\\.input\\.pinyin/" && break\n'
            '        sleep 1\n'
            '    done\n'
            '    ime enable --user 0 com.h700.input.pinyin/.PinyinService || true\n'
            '    ime set --user 0 com.h700.input.pinyin/.PinyinService || true\n'
            '    touch "$STATE/pinyin_ime.done"\n'
            'fi\n'
        )
        txt = txt.replace('mkdir -p /data/setupcompleted', pinyin_snippet + 'mkdir -p /data/setupcompleted', 1)

    if 'READ_MEDIA_IMAGES' not in txt:
        perms_snippet = (
            'for PKG in org.es_de.frontend com.retroarch.aarch64 org.ppsspp.ppsspp com.armsx2.nightly dev.legacy.eden_emulator org.dolphinemu.mmjr bin.mt.plus; do\n'
            '    pm grant --user 0 "$PKG" android.permission.READ_EXTERNAL_STORAGE 2>/dev/null || true\n'
            '    pm grant --user 0 "$PKG" android.permission.WRITE_EXTERNAL_STORAGE 2>/dev/null || true\n'
            '    pm grant --user 0 "$PKG" android.permission.READ_MEDIA_IMAGES 2>/dev/null || true\n'
            '    pm grant --user 0 "$PKG" android.permission.READ_MEDIA_VIDEO 2>/dev/null || true\n'
            '    pm grant --user 0 "$PKG" android.permission.READ_MEDIA_AUDIO 2>/dev/null || true\n'
            '    appops set "$PKG" LEGACY_STORAGE allow 2>/dev/null || true\n'
            '    appops set "$PKG" MANAGE_EXTERNAL_STORAGE allow 2>/dev/null || true\n'
            '    appops set --uid "$PKG" MANAGE_EXTERNAL_STORAGE allow 2>/dev/null || true\n'
            'done\n'
        )
        txt = txt.replace('mkdir -p /data/setupcompleted', perms_snippet + 'mkdir -p /data/setupcompleted', 1)

    if has_h700_release and 'PINYIN_IME=' not in txt:
        pinyin_wait_snippet = (
            'if installed com.h700.input.pinyin; then\n'
            '    for _ in $(seq 1 15); do\n'
            '        ime list -a -s 2>/dev/null | grep -q "^com\\.h700\\.input\\.pinyin/" && break\n'
            '        sleep 1\n'
            '    done\n'
            '    PINYIN_IME=$(ime list -a -s 2>/dev/null | grep "^com\\.h700\\.input\\.pinyin/" | head -n 1 || true)\n'
            '    if [ -n "$PINYIN_IME" ]; then\n'
            '        ime enable --user 0 "$PINYIN_IME" 2>/dev/null || true\n'
            '        ime set --user 0 "$PINYIN_IME" 2>/dev/null || true\n'
            '        rm -f "$STATE/pinyin-registration.pending"\n'
            '    fi\n'
            'fi\n'
        )
        txt = txt.replace('mkdir -p /data/setupcompleted', pinyin_wait_snippet + 'mkdir -p /data/setupcompleted', 1)

    if 'development_settings_enabled 1' not in txt:
        usb_snippet = (
            'settings put global development_settings_enabled 1 2>/dev/null || true\n'
            'settings put global adb_enabled 1 2>/dev/null || true\n'
            'setprop persist.sys.usb.config mtp,adb 2>/dev/null || true\n'
            'svc usb setFunctions mtp 2>/dev/null || true\n'
        )
        txt = txt.replace('mkdir -p /data/setupcompleted', usb_snippet + 'mkdir -p /data/setupcompleted', 1)
    return txt


def patch_boot_for_share(
    boot_raw: bytes, *, with_ps2: bool = False, postprocess: Callable[[str], str] | None = None,
    share_defaults: bool = False, input_profile: str | None = None, rooted_debugging: bool = False,
    rg34sp_2gb_io: bool = False,
) -> tuple[bytes, str]:
    parsed = d2.parse_boot_v2(boot_raw)
    entries = d2.unpack_cpio_newc(zlib.decompress(parsed["ramdisk_gz"], 16 + zlib.MAX_WBITS))
    new_entries = []
    new_txt = None
    for name, meta, data in entries:
        if name == "grow/h700-initial-setup.sh":
            new_txt = data.decode("utf-8")
            if "esde_frontend_handoff() {" not in new_txt:
                new_txt = transform_init_sh_for_share(new_txt, with_ps2=with_ps2)
            new_txt = ensure_share_boot_patches(new_txt, with_ps2=with_ps2)
            if postprocess is not None:
                new_txt = postprocess(new_txt)
            if share_defaults:
                new_txt = configure_first_boot(new_txt)
            new_txt = patch_gamma_apps_init_sh(patch_magisk_init_sh(with_initial_media_volume(new_txt)))
            new_txt = with_h700_emulators(new_txt)
            if "share_esde_defaults() {" in new_txt:
                new_txt = configure_esde_handoff(new_txt)
            new_txt = optimize_setup_swap(new_txt)
            if rooted_debugging:
                from h700_grow_userdata import configure_rg34xxsp_rooted_debugging
                new_txt = configure_rg34xxsp_rooted_debugging(new_txt)
            if rg34sp_2gb_io:
                from rg34sp_boot_io import configure
                new_txt = configure(new_txt)
            data = new_txt.encode("utf-8")
        elif name == "grow/grow-userdata.sh":
            data = NEW_GROW_SH
        new_entries.append((name, meta, data))
    assert new_txt is not None, "Missing grow/h700-initial-setup.sh in boot"
    cmdline, new_entries = apply_native_input(parsed, new_entries, input_profile)
    if uses_uboot_selector(entries):
        cmdline = model_cmdline(cmdline)
    new_entries = enable_bluetooth_in_ramdisk(new_entries)
    new_entries = apply_magisk_ramdisk(new_entries)
    new_entries = apply_grow_userdata_ramdisk(new_entries)
    new_cpio = d2.pack_cpio_newc(new_entries)
    comp = zlib.compressobj(9, zlib.DEFLATED, 16 + zlib.MAX_WBITS)
    new_rd_gz = comp.compress(new_cpio) + comp.flush()
    rebuilt = d2.rebuild_boot_v2(parsed, cmdline, new_rd_gz)
    assert len(rebuilt) <= BOOT_SIZE, f"boot too large: {len(rebuilt)} > {BOOT_SIZE}"
    return rebuilt + b"\x00" * (BOOT_SIZE - len(rebuilt)), new_txt


def ext4_file_layout(f, part_off: int, reader, ino: int) -> tuple[int, list[tuple[int, int, int]]]:
    inode = reader.read_inode(ino)
    size = struct.unpack_from("<I", inode, 4)[0] | (struct.unpack_from("<I", inode, 0x6C)[0] << 32)
    eh = inode[0x28 : 0x28 + 60]

    def walk_eh(buf: bytes) -> list[tuple[int, int, int]]:
        magic, entries, _max, depth, _gen = struct.unpack_from("<HHHHI", buf, 0)
        assert magic == 0xF30A, f"Unsupported ext4 extent magic: {hex(magic)}"
        out: list[tuple[int, int, int]] = []
        if depth == 0:
            for i in range(entries):
                ee_block, ee_len, ee_start_hi, ee_start_lo = struct.unpack_from("<IHHI", buf, 12 + i * 12)
                if ee_len <= 0x8000:
                    out.append((ee_block, ee_len, (ee_start_hi << 32) | ee_start_lo))
        else:
            for i in range(entries):
                ei_block, ei_leaf_lo, ei_leaf_hi, _ = struct.unpack_from("<IIHH", buf, 12 + i * 12)
                f.seek(part_off + ((ei_leaf_hi << 32) | ei_leaf_lo) * 4096)
                out.extend(walk_eh(f.read(4096)))
        return out

    return size, walk_eh(eh)


def read_ext4_file(f, part_off: int, reader, ino: int) -> bytes:
    size, extents = ext4_file_layout(f, part_off, reader, ino)
    data = bytearray(size)
    for lblock, length, pblock in extents:
        f.seek(part_off + pblock * 4096)
        chunk = f.read(length * 4096)
        off = lblock * 4096
        n = min(len(chunk), size - off)
        if n > 0:
            data[off : off + n] = chunk[:n]
    return bytes(data)


def ext4_file_matches(f, part_off: int, reader, ino: int, local: Path) -> bool:
    size, extents = ext4_file_layout(f, part_off, reader, ino)
    if size != local.stat().st_size:
        return False
    position = 0
    with local.open("rb") as source:
        for logical, blocks, physical in extents:
            expected_off = logical * 4096
            if expected_off < position:
                return False
            while position < expected_off:
                gap = min(expected_off - position, size - position, CHUNK)
                if gap <= 0:
                    return False
                if source.read(gap) != b"\x00" * gap:
                    return False
                position += gap
            f.seek(part_off + physical * 4096)
            remaining = min(blocks * 4096, size - position)
            while remaining:
                count = min(remaining, CHUNK)
                if f.read(count) != source.read(count):
                    return False
                remaining -= count
                position += count
    return position == size


def find_sys_offset(img_path: Path) -> int:
    with img_path.open("rb") as f:
        f.seek(512)
        hdr = f.read(512)
        pe_lba = struct.unpack_from("<Q", hdr, 72)[0]
        num_pe = struct.unpack_from("<I", hdr, 80)[0]
        sz_pe = struct.unpack_from("<I", hdr, 84)[0]
        f.seek(pe_lba * 512)
        pe_data = f.read(num_pe * sz_pe)
        for i in range(num_pe):
            e = pe_data[i * sz_pe : (i + 1) * sz_pe]
            if e[:16] == b"\x00" * 16:
                continue
            s_lba, _ = struct.unpack_from("<QQ", e, 32)
            name = e[56:128].decode("utf-16-le").rstrip("\x00")
            if name == "system":
                return s_lba * 512
    raise RuntimeError(f"system partition not found in {img_path}")


SCRAPE_PLAT_ALIASES = {
    "fbneo": ("fbneo", "arcade"),
    "nes": ("nes", "fc"),
    "snes": ("snes", "sfc"),
    "psx": ("psx", "ps1"),
    "gb": ("gb",),
    "gbc": ("gbc",),
    "gba": ("gba",),
    "ps2": ("ps2",),
    "psp": ("psp",),
}


def share_esde_reference(source_image: Path) -> Iterator[tuple[str, bytes]]:
    """优先从现有分享版读取设置和主题，原版底座才读取参考包。"""
    root = "/media/0/ES-DE"
    settings = (
        "settings/es_settings.xml",
        "custom_systems/es_find_rules.xml",
        "custom_systems/es_systems.xml",
    )
    theme = f"themes/{ESDE_THEME}"
    references = (source_image, SHARE_IMAGE_DIR / "GammaOS-H700-rg28xx.img",
                  ESDE_STAGE_DIR / "GammaOS-H700-rg28xx.img")
    for reference in dict.fromkeys(references):
        if not reference.is_file():
            continue
        with reference.open("rb") as f:
            ext = reader_class()(f, UD_OFF)
            theme_ino = find_ino(ext, f"{root}/{theme}")
            settings_inodes = [find_ino(ext, f"{root}/{path}") for path in settings]
            if theme_ino is not None and all(settings_inodes):
                for path, inode in zip(settings, settings_inodes, strict=True):
                    yield path, read_ext4_file(f, UD_OFF, ext, inode)

                def theme_files(parent: str, inode: int) -> Iterator[tuple[str, bytes]]:
                    for name, child, kind in ext.list_dir(inode):
                        if name in (".", ".."):
                            continue
                        path = f"{parent}/{name}"
                        if kind == 2:
                            yield from theme_files(path, child)
                        elif kind == 1:
                            yield path, read_ext4_file(f, UD_OFF, ext, child)

                yield from theme_files(theme, theme_ino)
                return
    with tarfile.open(ESDE_SD_TAR, "r|gz") as archive:
        for member in archive:
            path = member.name.removeprefix("./")
            if member.isfile() and (path in settings or path.startswith(theme + "/")):
                yield path, archive.extractfile(member).read()


def share_ps2_reference() -> dict[str, tuple[str, bytes]]:
    for directory in (SHARE_IMAGE_DIR, ESDE_STAGE_DIR):
        image = directory / "GammaOS-H700-rg35xxh.img"
        if not image.is_file():
            continue
        with image.open("rb") as f:
            ext = reader_class()(f, UD_OFF)
            gamelist = find_ino(ext, "/media/0/ES-DE/gamelists/ps2/gamelist.xml")
            if gamelist is None:
                continue
            games = ET.fromstring(read_ext4_file(f, UD_OFF, ext, gamelist)).findall("game")
            data = {}
            for game in games:
                path = Path(game.findtext("path"))
                if path.name not in PS2_ROMS:
                    continue
                ino = find_ino(ext, f"/media/0/ES-DE/downloaded_media/ps2/covers/{path.stem}.png")
                cov_bytes = read_ext4_file(f, UD_OFF, ext, ino) if ino is not None else b""
                data[path.name] = game.findtext("name") or PS2_TITLES.get(path.name, path.stem), cov_bytes
            return data
    return {}


def build_esde_share_payload(src_img: Path, work_dir: Path, *, with_ps2: bool = False, has_h700_release: bool = False) -> tuple[Path, list[tuple[Path, str]], dict]:
    """Build esde-appdata.tar.gz (DataStore) & stage /media/0/ES-DE files + covers."""
    with src_img.open("rb") as image:
        system = reader_class()(image, find_sys_offset(src_img)) if with_ps2 else None
        mmjr2 = system is not None and all(find_ino(system, "/system/app/H700Dolphin/" + name)
                                           for name in ("base.apk", "split_config.h700core.apk"))
    assert ESDE_APK.exists(), f"Missing ES-DE APK: {ESDE_APK}"
    assert ESDE_SD_TAR.exists(), f"Missing ES-DE reference tar: {ESDE_SD_TAR}"

    esde_appdata = work_dir / "esde-appdata.tar.gz"
    pb_bytes = encode_preferences_pb({
        "startupCounter": 1,
        "appDataDirectory": "/storage/emulated/0/ES-DE",
        "appDataDirectoryUri": "content://com.android.externalstorage.documents/tree/primary%3AES-DE",
        "romDirectory": "/storage/emulated/0/ROMs",
        "romDirectoryUri": "content://com.android.externalstorage.documents/tree/primary%3AROMs",
    })
    with tarfile.open(esde_appdata, "w:gz") as tf:
        rel = "data/data/org.es_de.frontend/files/datastore/settings.preferences_pb"
        info = tarfile.TarInfo(rel)
        info.size = len(pb_bytes)
        info.mode = 0o600
        tf.addfile(info, io.BytesIO(pb_bytes))

    esde_stage = work_dir / "esde_sd_stage"
    if esde_stage.exists():
        shutil.rmtree(esde_stage)
    esde_stage.mkdir(parents=True, exist_ok=True)
    sd_items: list[tuple[Path, str]] = []

    for path, data in share_esde_reference(src_img):
        if path == "settings/es_settings.xml":
            txt = data.decode("utf-8", "replace")
            txt = esde_settings(txt)
            txt = re.sub(r'<string name="Theme" value="[^"]*" />', f'<string name="Theme" value="{ESDE_THEME}" />', txt)
            txt = re.sub(r'<string name="ApplicationLanguage" value="[^"]*" />', '<string name="ApplicationLanguage" value="zh_CN" />', txt)
            txt = re.sub(r'<string name="MediaDirectory" value="[^"]*" />', '<string name="MediaDirectory" value="/storage/emulated/0/ES-DE/downloaded_media" />', txt)
            if 'name="ROMDirectory"' not in txt:
                txt = txt.rstrip() + '\n<string name="ROMDirectory" value="/storage/emulated/0/ROMs" />\n'
            else:
                txt = re.sub(r'<string name="ROMDirectory" value="[^"]*" />', '<string name="ROMDirectory" value="/storage/emulated/0/ROMs" />', txt)
            dst = esde_stage / "settings" / "es_settings.xml"
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(txt.encode("utf-8"))
            sd_items.append((dst, "/media/0/ES-DE/settings/es_settings.xml"))
        elif path == "custom_systems/es_find_rules.xml":
            txt = data.decode("utf-8", "replace")
            if mmjr2:
                from h700_wii_frontend import wii_xml
                txt = wii_xml(txt, "es_find_rules.xml", ESDE_APK)
            if 'name="ARMSX2"' not in txt:
                armsx2_rule = (
                    '    <emulator name="ARMSX2">\n'
                    '        <rule type="androidpackage">\n'
                    '            <entry>com.armsx2.nightly/com.armsx2.MainActivity</entry>\n'
                    '        </rule>\n'
                    '    </emulator>\n'
                )
                txt = txt.replace("</ruleList>", armsx2_rule + "</ruleList>", 1)
            if 'name="DOLPHIN"' not in txt:
                dolphin_rule = (
                    '    <emulator name="DOLPHIN">\n'
                    '        <rule type="androidpackage">\n'
                    '            <entry>org.dolphinemu.mmjr/org.dolphinemu.dolphinemu.ui.main.MainActivity</entry>\n'
                    '            <entry>org.dolphinemu.dolphinemu/.activities.EmulationActivity</entry>\n'
                    '        </rule>\n'
                    '    </emulator>\n'
                )
                txt = txt.replace("</ruleList>", dolphin_rule + "</ruleList>", 1)
            if "dev.legacy.eden_emulator/" not in txt:
                txt = txt.replace(
                    "<entry>dev.eden.eden_emulator/org.yuzu.yuzu_emu.activities.EmulationActivity</entry>",
                    "<entry>dev.legacy.eden_emulator/org.yuzu.yuzu_emu.activities.EmulationActivity</entry>\n"
                    "            <entry>dev.eden.eden_emulator/org.yuzu.yuzu_emu.activities.EmulationActivity</entry>",
                    1,
                )
            dst = esde_stage / "custom_systems" / "es_find_rules.xml"
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(txt.encode("utf-8"))
            sd_items.append((dst, "/media/0/ES-DE/custom_systems/es_find_rules.xml"))
        elif path == "custom_systems/es_systems.xml":
            txt = data.decode("utf-8", "replace")
            if mmjr2:
                from h700_wii_frontend import wii_xml
                txt = wii_xml(txt, "es_systems.xml", ESDE_APK)
            if "%EMULATOR_ARMSX2%" not in txt:
                ps2_sys = (
                    '    <system>\n'
                    '        <name>ps2</name>\n'
                    '        <fullname>Sony PlayStation 2</fullname>\n'
                    '        <path>%ROMPATH%/ps2</path>\n'
                    '        <extension>.chd .CHD .iso .ISO .cso .CSO .bin .BIN</extension>\n'
                    '        <command label="ARMSX2 (Standalone)">%EMULATOR_ARMSX2% %ACTION%=android.intent.action.VIEW %DATA%=%ROMSAF%</command>\n'
                    '        <platform>ps2</platform>\n'
                    '        <theme>ps2</theme>\n'
                    '    </system>\n'
                )
                txt = txt.replace("</systemList>", ps2_sys + "</systemList>", 1)
            eden_cmd = '        <command label="Eden (Standalone)">%EMULATOR_EDEN% %ACTION%=android.nfc.action.TECH_DISCOVERED %DATA%=%ROMPROVIDER%</command>'
            yuzu_cmd = '        <command label="yuzu (Standalone)">%EMULATOR_YUZU% %ACTION%=android.nfc.action.TECH_DISCOVERED %DATA%=%ROMPROVIDER%</command>'
            if eden_cmd in txt and yuzu_cmd in txt:
                txt = txt.replace("\n" + eden_cmd, "", 1).replace(yuzu_cmd, eden_cmd + "\n" + yuzu_cmd, 1)
            txt = patch_esde_arcade_systems(txt)
            dst = esde_stage / "custom_systems" / "es_systems.xml"
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(txt.encode("utf-8"))
            sd_items.append((dst, "/media/0/ES-DE/custom_systems/es_systems.xml"))
        elif path.startswith(f"themes/{ESDE_THEME}/"):
            rel = path
            dst = esde_stage / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
            sd_items.append((dst, f"/media/0/ES-DE/{rel}"))

    # Generate gamelist.xml & covers for all ROMs in source image (fallback to Bak rg35xxh for scrapes/artwork if already stripped)
    Ext4Reader = reader_class()
    stats = {"roms": 0, "covers": 0, "platforms": {}}
    psp_roms = list_psp_roms() if with_ps2 else {}
    ps2_reference = share_ps2_reference() if with_ps2 else {}
    fallback_art_img = src_img.parent / "GammaOS-H700-rg35xxh.img"
    if not fallback_art_img.is_file():
        fallback_art_img = BAK_DIR / "GammaOS-H700-rg35xxh.img"
    if not fallback_art_img.is_file():
        fallback_art_img = src_img
    with src_img.open("rb") as f, fallback_art_img.open("rb") as ff:
        ur = Ext4Reader(f, UD_OFF)
        fur = Ext4Reader(ff, UD_OFF)
        sc_ino = find_ino(ur, "/media/0/Freedeck/profile/scrapes.json")
        if sc_ino is not None:
            sc_results = json.loads(read_ext4_file(f, UD_OFF, ur, sc_ino).decode("utf-8")).get("results", {})
        else:
            f_sc = find_ino(fur, "/media/0/Freedeck/profile/scrapes.json")
            sc_results = json.loads(read_ext4_file(ff, UD_OFF, fur, f_sc).decode("utf-8")).get("results", {}) if f_sc else {}
        local_sc_file = ROOT / "local-integration" / "freedeck-assets" / "media" / "Freedeck" / "profile" / "scrapes.json"
        if local_sc_file.is_file():
            for lk, lv in json.loads(local_sc_file.read_text("utf-8")).get("results", {}).items():
                sc_results.setdefault(lk, lv)

        roms_ino = find_ino(ur, "/media/0/ROMs")
        plat_files: dict[str, list[str]] = {}
        if roms_ino is not None:
            for plat, pino, _ in sorted(ur.list_dir(roms_ino)):
                if plat in (".", "..") or (not with_ps2 and plat in ("psp", "ps2")):
                    continue
                plat_files[plat] = sorted(fn for fn, _, _ in ur.list_dir(pino) if fn not in (".", "..") and fn != "metadata.pegasus.txt")
        if with_ps2:
            plat_files["ps2"] = sorted(PS2_ROMS)
            plat_files["psp"] = sorted(psp_roms.keys())
            if SWITCH_ROM.is_file():
                plat_files["switch"] = [SWITCH_ROM.name]
            if WII_ROM.is_file():
                plat_files["wii"] = [WII_ROM.name]

        for plat, files in sorted(plat_files.items()):
            p_roms = 0
            p_covs = 0
            gl_lines = ['<?xml version="1.0"?>', "<gameList>"]
            for fn in files:
                if is_demo_rom(fn):
                    continue
                p_roms += 1
                title = Path(fn).stem
                art_rel = None
                for alias in SCRAPE_PLAT_ALIASES.get(plat, (plat,)):
                    entry = sc_results.get(f"local:{alias}:{fn}") or sc_results.get(f"local:{plat}@{alias}:{fn}")
                    if entry:
                        if not re.search(r"[\u3400-\u9fff]", title) and entry.get("name"):
                            title = entry["name"]
                        cu = entry.get("cover_url") or entry.get("sticker_url") or ""
                        prefix = "file:///storage/emulated/0/Freedeck/artwork/"
                        if cu.startswith(prefix):
                            art_rel = cu[len(prefix) :]
                        break

                if plat == "ps2":
                    if fn in ps2_reference:
                        title = ps2_reference[fn][0]
                    elif fn in PS2_TITLES:
                        title = PS2_TITLES[fn]
                elif plat == "switch" and fn == SWITCH_ROM.name:
                    title = "星露谷物语"
                elif plat == "wii" and fn == WII_ROM.name:
                    title = "胧村正 妖刀传"
                elif plat == "fbneo":
                    from h700_share_extras import ARCADE_CN_TITLES
                    title = ARCADE_CN_TITLES.get(fn, title)

                gl_lines.extend([
                    "\t<game>",
                    f"\t\t<path>./{xml_esc.escape(fn)}</path>",
                    f"\t\t<name>{xml_esc.escape(title)}</name>",
                    "\t</game>",
                ])
                if plat in ("switch", "wii"):
                    from h700_share_extras import stage_switch_wii_media
                    p_covs += stage_switch_wii_media(plat, fn, sd_items)
                    continue
                if plat == "psp" and fn in psp_roms:
                    media = PSP_SRC_DIR / "media" / Path(fn).stem
                    for local_name, kind in (("boxfront.jpg", "covers"), ("logo.png", "marquees"), ("video.mp4", "videos")):
                        local_media = media / local_name
                        if local_media.is_file():
                            sd_items.append((local_media, f"/media/0/ES-DE/downloaded_media/psp/{kind}/{Path(fn).stem}{local_media.suffix}"))
                            p_covs += int(kind == "covers")
                    continue
                if plat == "ps2" and fn in ps2_reference and ps2_reference[fn][1]:
                    cov_dst = esde_stage / "downloaded_media" / plat / "covers" / f"{Path(fn).stem}.png"
                    cov_dst.parent.mkdir(parents=True, exist_ok=True)
                    cov_dst.write_bytes(ps2_reference[fn][1])
                    sd_items.append((cov_dst, f"/media/0/ES-DE/downloaded_media/{plat}/covers/{cov_dst.name}"))
                    p_covs += 1
                    continue
                if art_rel:
                    art_bytes = None
                    art_ino = find_ino(ur, f"/media/0/Freedeck/artwork/{art_rel}")
                    if art_ino is not None:
                        art_bytes = read_ext4_file(f, UD_OFF, ur, art_ino)
                    else:
                        fart_ino = find_ino(fur, f"/media/0/Freedeck/artwork/{art_rel}")
                        if fart_ino is not None:
                            art_bytes = read_ext4_file(ff, UD_OFF, fur, fart_ino)
                        else:
                            local_art = ROOT / "local-integration" / "freedeck-assets" / "media" / "Freedeck" / "artwork" / art_rel
                            if local_art.is_file():
                                art_bytes = local_art.read_bytes()
                    if art_bytes is not None:
                        cov_dst = esde_stage / "downloaded_media" / plat / "covers" / f"{Path(fn).stem}.png"
                        cov_dst.parent.mkdir(parents=True, exist_ok=True)
                        cov_dst.write_bytes(art_bytes)
                        sd_items.append((cov_dst, f"/media/0/ES-DE/downloaded_media/{plat}/covers/{Path(fn).stem}.png"))
                        p_covs += 1
                else:
                    for cov_ext in (".png", ".jpg"):
                        cov_ino = find_ino(ur, f"/media/0/ES-DE/downloaded_media/{plat}/covers/{Path(fn).stem}{cov_ext}")
                        if cov_ino is not None:
                            art_bytes = read_ext4_file(f, UD_OFF, ur, cov_ino)
                            cov_dst = esde_stage / "downloaded_media" / plat / "covers" / f"{Path(fn).stem}{cov_ext}"
                            cov_dst.parent.mkdir(parents=True, exist_ok=True)
                            cov_dst.write_bytes(art_bytes)
                            sd_items.append((cov_dst, f"/media/0/ES-DE/downloaded_media/{plat}/covers/{Path(fn).stem}{cov_ext}"))
                            p_covs += 1
                            break

            gl_lines.append("</gameList>")
            if p_roms > 0:
                gl_dst = esde_stage / "gamelists" / plat / "gamelist.xml"
                gl_dst.parent.mkdir(parents=True, exist_ok=True)
                gamelist_xml = "\n".join(gl_lines) + "\n"
                if plat == "wii" and mmjr2:
                    from h700_wii_frontend import retain_wii_choices
                    original = find_ino(ur, "/media/0/ES-DE/gamelists/wii/gamelist.xml")
                    if original:
                        gamelist_xml = retain_wii_choices(gamelist_xml, read_ext4_file(f, UD_OFF, ur, original).decode("utf-8"))
                if plat == "fbneo":
                    gamelist_xml = patch_esde_arcade_games(gamelist_xml)
                gl_dst.write_bytes(gamelist_xml.encode("utf-8"))
                sd_items.append((gl_dst, f"/media/0/ES-DE/gamelists/{plat}/gamelist.xml"))
            stats["platforms"][plat] = {"roms": p_roms, "covers": p_covs}
            stats["roms"] += p_roms
            stats["covers"] += p_covs

    return esde_appdata, sd_items, stats


def list_psp_roms() -> dict[str, Path]:
    roms = {p.name: p for p in PSP_SRC_DIR.iterdir()
            if p.is_file() and p.suffix.lower() in {".iso", ".cso", ".chd", ".pbp"} and p.name in PSP_INCLUDED}
    if not roms:
        raise ValueError(f"PSP 目录中没有游戏文件：{PSP_SRC_DIR}")
    return roms


def expand_share_gpt(image: Path, userdata_size: int) -> None:
    sector = 512
    assert userdata_size % sector == 0
    with image.open("r+b") as f:
        old_gpt = check_gpt(f)
        userdata = next(p for p in old_gpt["partitions"] if p["offset"] == UD_OFF)
        assert userdata_size >= userdata["size"]
        if userdata_size == userdata["size"]:
            return
        f.seek(0)
        mbr = bytearray(f.read(sector))
        primary = bytearray(f.read(sector))
        entries_lba, count, width = struct.unpack_from("<QII", primary, 72)
        f.seek(entries_lba * sector)
        entries = bytearray(f.read(count * width))
        entry_offset = next(pos for pos in range(0, len(entries), width)
                            if struct.unpack_from("<Q", entries, pos + 32)[0] == UD_OFF // sector)
        new_last = (UD_OFF + userdata_size) // sector - 1
        backup_lba = new_last + 1 + (len(entries) + sector - 1) // sector
        struct.pack_into("<Q", entries, entry_offset + 40, new_last)
        struct.pack_into("<I", mbr, 0x1BE + 12, backup_lba)
        struct.pack_into("<Q", primary, 32, backup_lba)
        struct.pack_into("<Q", primary, 48, new_last)
        struct.pack_into("<I", primary, 88, zlib.crc32(entries))
        backup = bytearray(primary)
        struct.pack_into("<QQ", backup, 24, backup_lba, 1)
        struct.pack_into("<Q", backup, 72, new_last + 1)
        for header in (primary, backup):
            header_size = struct.unpack_from("<I", header, 12)[0]
            struct.pack_into("<I", header, 16, 0)
            struct.pack_into("<I", header, 16, zlib.crc32(header[:header_size]))
        f.seek(0)
        f.write(mbr)
        f.write(primary)
        f.seek(entries_lba * sector)
        f.write(entries)
        f.seek((new_last + 1) * sector)
        f.write(entries)
        f.seek(backup_lba * sector)
        f.write(backup)
        f.truncate((backup_lba + 1) * sector)
        actual = check_gpt(f)
        assert next(p for p in actual["partitions"] if p["offset"] == UD_OFF)["size"] == userdata_size


def collect_rm_tree(reader, remote_dir: str, cmds: list[str]) -> None:
    ino = find_ino(reader, remote_dir)
    if ino is None:
        return
    for name, child_ino, ftype in reader.list_dir(ino):
        if name in (".", ".."):
            continue
        child_path = f"{remote_dir}/{name}"
        is_dir = ftype == 2
        if not is_dir and ftype == 0:
            imode = struct.unpack_from("<H", reader.read_inode(child_ino), 0)[0]
            is_dir = (imode & 0o170000) == 0o040000
        if is_dir:
            collect_rm_tree(reader, child_path, cmds)
        else:
            cmds.append(f'rm "{child_path}"')
    cmds.append(f'rmdir "{remote_dir}"')


def resolve_integrated_emulator_base(name: str, src_img: Path, *, in_place: bool = False, release=None, overlay=None):
    """Open-source build uses the user-supplied base image directly without private signing/binding."""
    return src_img, None


def build_share_image(
    name: str, *, compress_zip: bool = False, in_place: bool = False,
    source_dir: Path | None = None, image_dir: Path = SHARE_IMAGE_DIR,
    prepared_armsx2: Path | None = None,
    prepared_retroarch: Path | None = None,
    auto_shrink: bool = True,
    release=None, overlay=None, replace_existing=False,
) -> dict:
    if not re.fullmatch(r"GammaOS-H700-[A-Za-z0-9-]+\.img", name):
        raise ValueError(f"无效的 H700 分享镜像文件名：{name}")
    assert HOME_APK.exists(), f"Missing {HOME_APK}; run build_share_home_apk.py first"
    ESDE_STAGE_DIR.mkdir(parents=True, exist_ok=True)
    image_dir.mkdir(parents=True, exist_ok=True)
    release_img = image_dir / name
    if release_img.exists() and not replace_existing:
        raise FileExistsError(f"同名成品已存在，请选择独立输出目录，或显式指定 --replace-existing：{release_img}")
    if source_dir is not None:
        src_img = source_dir / name
        assert src_img.is_file(), f"Missing source image: {src_img}"
    elif in_place:
        assert release_img.exists(), f"Missing target image in ES-DE/: {release_img}"
        src_img = release_img
    else:
        src_img = BAK_DIR / name
        assert src_img.exists(), f"Missing source image: {src_img}"
    src_img, bound = resolve_integrated_emulator_base(name, src_img, in_place=in_place, release=release, overlay=overlay)

    img_work = WORK / name
    if img_work.exists():
        shutil.rmtree(img_work)
    img_work.mkdir(parents=True, exist_ok=True)

    dst_img = img_work / name
    t0 = time.time()
    print(f"[1/5] Copying {src_img} -> {dst_img} (sparse)...", flush=True)
    copy_sparse_image(src_img, dst_img)

    Ext4Reader = reader_class()

    with_ps2 = has_extended_roms(name)
    psp_roms = list_psp_roms() if with_ps2 else {}
    with dst_img.open("rb") as f:
        userdata_size = next(p["size"] for p in check_gpt(f)["partitions"] if p["offset"] == UD_OFF)
    target_userdata_size = max(userdata_size, PSP_USERDATA_SIZE) if psp_roms else userdata_size

    print(f"[2/5] Patching boot ramdisk for share mode (with_ps2={with_ps2})...", flush=True)
    with dst_img.open("rb") as f:
        f.seek(BOOT_OFF)
        boot_raw = f.read(BOOT_SIZE)
    input_profile = profile_for(name)
    new_boot, new_boot_txt = patch_boot_for_share(
        boot_raw, with_ps2=with_ps2, share_defaults=True, input_profile=input_profile,
        rooted_debugging=name.lower() in {"gammaos-h700-rg34xxsp.img", "gammaos-h700-rg34xxsp-2gb.img"},
        rg34sp_2gb_io=name.lower() == "gammaos-h700-rg34xxsp-2gb.img",
    )
    has_h700_release = "/system/etc/h700-release/config/apply.sh" in new_boot_txt
    if bound is not None and not has_h700_release:
        raise ValueError("ES-DE 转换移除了签发配置的首启入口")
    with dst_img.open("r+b") as f:
        f.seek(BOOT_OFF)
        f.write(new_boot)

    print(f"[3/5] Building ES-DE covers/configs & patching vendor (remove FreeDeck, add ES-DE + Home.apk)...", flush=True)
    esde_appdata_tar, esde_sd_items, esde_stats = build_esde_share_payload(
        src_img, img_work, with_ps2=with_ps2, has_h700_release=has_h700_release,
    )
    es_config = next(src for src, target in esde_sd_items if target == "/media/0/ES-DE/settings/es_settings.xml")
    es_sort = img_work / ESDE_SORTING
    es_sort.write_bytes(esde_sorting("").encode("utf-8"))
    psp_input = img_work / PSP_PRESET
    if not has_h700_release:
        ppsspp_preset(src_img, psp_input, with_games=with_ps2)
    print(f"  ES-DE sync: {esde_stats['roms']} ROMs, {esde_stats['covers']} covers, {len(esde_sd_items)} SD files", flush=True)
    ra_presets_tar = img_work / "ra-presets.tar.gz"
    build_ra_presets_tar(ra_presets_tar)
    ra_share_lite_tar = img_work / RA_SHARE_LITE
    build_ra_share_lite_tar(src_img, ra_share_lite_tar)
    ra_firmware_tar = img_work / FIRMWARE_ARCHIVE
    build_ra_firmware_archive(ra_firmware_tar)
    armsx2_appdata_tar = img_work / "armsx2-appdata.tar.gz"
    if with_ps2 and not has_h700_release:
        build_armsx2_appdata_tar(armsx2_appdata_tar)

    ctx_file = img_work / "vendor_file.ctx"
    ctx_file.write_bytes(b"u:object_r:vendor_file:s0\x00")
    ven_work = img_work / "vendor.ext4"
    dump_sparse_slice(dst_img, VEN_OFF, VEN_SIZE, ven_work)
    with ven_work.open("rb") as f:
        vr = Ext4Reader(f, 0)
        vcmds: list[str] = []
        removed_vendor_files = [
            "freedeck-coffee-1.7.7.apk",
            "freedeck-tea-1.8.6.apk",
            "freedeck-tea-1.9.0.apk",
            "freedeck-tea-1.9.0-opt.apk",
            "freedeck-home.apk",
            "freedeck-profile.tar.gz",
            "freedeck-appdata.tar.gz",
            "daijisho-share.tar.gz",
        ]
        if not with_ps2 or has_h700_release:
            removed_vendor_files.extend(("armsx2-nightly.apk", "armsx2-appdata.tar.gz"))
        if has_h700_release:
            removed_vendor_files.append(PSP_PRESET)
        for rem_name in removed_vendor_files:
            if find_ino(vr, f"/preinstall/{rem_name}") is not None:
                vcmds.append(f'rm "/preinstall/{rem_name}"')
        vcmds.append('cd "/preinstall"')
        vendor_files = [
            ("Home.apk", HOME_APK),
            ("mt-manager.apk", MT_APK),
            ("via-browser.apk", ASSETS / "via-browser.apk"),
            ("coolapk.apk", ASSETS / "coolapk.apk"),
            ("aiwu.apk", ASSETS / "aiwu.apk"),
            ("ES-DE.apk", ESDE_APK),
            ("esde-appdata.tar.gz", esde_appdata_tar),
            (ESDE_SETTINGS, es_config),
            (ESDE_SORTING, es_sort),
            ("ra-presets.tar.gz", ra_presets_tar),
            (RA_SHARE_LITE, ra_share_lite_tar),
            (FIRMWARE_ARCHIVE, ra_firmware_tar),
        ]
        if not has_h700_release:
            vendor_files.append((PSP_PRESET, psp_input))
        if not has_h700_release and "install_single org.ppsspp.ppsspp " in new_boot_txt:
            vendor_files.append(("ppsspp.apk", PPSSPP_OPENGL))
        if prepared_retroarch is not None:
            vendor_files.append(("RetroArch_G_v1.22.2.apk", prepared_retroarch))
        if with_ps2 and not has_h700_release:
            armsx2_apk = prepared_armsx2
            if armsx2_apk is None:
                armsx2_apk = img_work / "ARMSX2.apk"
                build_share_armsx2(armsx2_apk)
            vendor_files.append(("armsx2-nightly.apk", armsx2_apk))
            vendor_files.append(("armsx2-appdata.tar.gz", armsx2_appdata_tar))
        if with_ps2 and has_h700_release:
            from h700_share_extras import build_ps2_bios_tar
            ps2_bios_tar = build_ps2_bios_tar(img_work / "ps2-bios.tar.gz")
            if ps2_bios_tar is not None:
                vendor_files.append(("ps2-bios.tar.gz", ps2_bios_tar))
        if not has_h700_release and PINYIN_APK.is_file():
            vendor_files.append(("H700-Pinyin-Android13.apk", PINYIN_APK))
        for remote_name, local_file in vendor_files:
            if find_ino(vr, f"/preinstall/{remote_name}") is not None:
                vcmds.append(f'rm "{remote_name}"')
            vcmds.extend([
                f'write "{to_cyg(local_file)}" "{remote_name}"',
                f'sif "{remote_name}" mode 0100644',
                f'sif "{remote_name}" uid 0',
                f'sif "{remote_name}" gid 0',
                f'ea_set -f "{to_cyg(ctx_file)}" "{remote_name}" security.selinux',
            ])
        if input_profile:
            module_file = img_work / Path(MODULE_PATH).name
            module_file.write_bytes(native_input()[0])
            add_debugfs_file(vcmds, vr, "/modules", module_file.name, module_file, ctx_file)
        vcmds.extend(build_bt_vendor_debugfs_cmds(vr, img_work / "bt_stage"))
        vcmds.extend(build_gamma_apps_vendor_debugfs_cmds(vr, img_work / "gamma_apps_stage"))
        # 暂停息屏调频，排除其对待机唤醒的影响。
        for power_opt_file in ("/etc/init/h700-power-opt.rc", "/bin/h700-power-governor.sh"):
            if find_ino(vr, power_opt_file) is not None:
                vcmds.append(f'rm "{power_opt_file}"')
    vdbg = img_work / "vendor.debugfs"
    vdbg.write_text("\n".join(vcmds) + "\n", encoding="utf-8")
    run_tool([DEBUGFS, "-w", "-f", to_cyg(vdbg), to_cyg(ven_work)])
    run_tool([E2FSCK, "-f", "-n", to_cyg(ven_work)])
    write_slice_sparse(dst_img, VEN_OFF, ven_work)

    print(f"[4/5] Patching userdata (remove /media/0/Freedeck & demo ROMs, write /media/0/ES-DE)...", flush=True)
    media_ctx = img_work / "media_rw.ctx"
    media_ctx.write_bytes(b"u:object_r:media_rw_data_file:s0\x00")
    ud_work = img_work / "userdata.ext4"
    dump_sparse_slice(dst_img, UD_OFF, userdata_size, ud_work)
    if target_userdata_size > userdata_size:
        run_tool([E2FSCK, "-f", "-n", to_cyg(ud_work)])
        run_tool([RESIZE2FS, to_cyg(ud_work), f"{target_userdata_size // 1024**3}G"])
        expand_share_gpt(dst_img, target_userdata_size)
    removed_demos = 0
    created_dirs: set[str] = set()

    def ensure_ud_dir(cmds_list: list[str], r_ur, rdir: str, *, force_prefix: str | None = None) -> None:
        parts = [p for p in rdir.split("/") if p]
        cur = ""
        for p in parts:
            cur += "/" + p
            if cur in created_dirs:
                continue
            created_dirs.add(cur)
            forced = force_prefix is not None and (cur == force_prefix or cur.startswith(force_prefix + "/"))
            if forced or find_ino(r_ur, cur) is None:
                parent = cur.rsplit("/", 1)[0] or "/"
                cmds_list.extend([
                    f'cd "{parent}"',
                    f'mkdir "{p}"',
                    f'sif "{p}" mode 040775',
                    f'sif "{p}" uid 1023',
                    f'sif "{p}" gid 1023',
                    f'ea_set -f "{to_cyg(media_ctx)}" "{p}" security.selinux',
                ])

    with ud_work.open("rb") as f:
        ur = Ext4Reader(f, 0)
        ucmds: list[str] = []
        collect_rm_tree(ur, "/media/0/Freedeck", ucmds)
        esde_existed = find_ino(ur, "/media/0/ES-DE") is not None
        collect_rm_tree(ur, "/media/0/ES-DE", ucmds)
        if not with_ps2:
            for platform in ("psp", "ps2"):
                collect_rm_tree(ur, f"/media/0/ROMs/{platform}", ucmds)
        roms_ino = find_ino(ur, "/media/0/ROMs")
        if roms_ino is not None:
            for plat_name, plat_ino, _ in ur.list_dir(roms_ino):
                if plat_name in (".", "..") or (not with_ps2 and plat_name in ("psp", "ps2")):
                    continue
                for rname, _, _ in ur.list_dir(plat_ino):
                    if rname in (".", ".."):
                        continue
                    if is_demo_rom(rname):
                        ucmds.append(f'rm "/media/0/ROMs/{plat_name}/{rname}"')
                        removed_demos += 1
        for local_p, remote_p in esde_sd_items:
            rdir, fname = remote_p.rsplit("/", 1)
            ensure_ud_dir(ucmds, ur, rdir, force_prefix="/media/0/ES-DE" if esde_existed else None)
            ucmds.extend([
                f'cd "{rdir}"',
                f'write "{to_cyg(local_p)}" "{fname}"',
                f'sif "{fname}" mode 0100664',
                f'sif "{fname}" uid 1023',
                f'sif "{fname}" gid 1023',
                f'ea_set -f "{to_cyg(media_ctx)}" "{fname}" security.selinux',
            ])
        from h700_share_extras import build_overlay_payload

        model_key = name.removeprefix("GammaOS-H700-").removesuffix(".img")
        for ov_dir in ("/media/0/RetroArch/overlays", "/media/0/RetroArch/config"):
            collect_rm_tree(ur, ov_dir, ucmds)
        for local_p, remote_p in build_overlay_payload(img_work / "extras", model_key):
            rdir, fname = remote_p.rsplit("/", 1)
            ensure_ud_dir(ucmds, ur, rdir, force_prefix="/media/0/RetroArch")
            ucmds.extend([
                f'cd "{rdir}"',
                f'write "{to_cyg(local_p)}" "{fname}"',
                f'sif "{fname}" mode 0100664',
                f'sif "{fname}" uid 1023',
                f'sif "{fname}" gid 1023',
                f'ea_set -f "{to_cyg(media_ctx)}" "{fname}" security.selinux',
            ])
        if with_ps2:
            ensure_ud_dir(ucmds, ur, "/media/0/ROMs/ps2")
            ps2_ino = find_ino(ur, "/media/0/ROMs/ps2")
            if ps2_ino is not None:
                for old_name, _, _ in ur.list_dir(ps2_ino):
                    if old_name not in (".", "..") and old_name not in PS2_ROMS:
                        ucmds.append(f'rm "/media/0/ROMs/ps2/{old_name}"')
            for rname in PS2_ROMS:
                if find_ino(ur, f"/media/0/ROMs/ps2/{rname}") is None:
                    src_ps2 = PS2_SRC_DIR / rname
                    if not src_ps2.exists():
                        src_ps2 = WORK / "ps2-roms" / rname
                    assert src_ps2.exists(), f"Missing PS2 ROM: {src_ps2}"
                    ucmds.extend([
                        'cd "/media/0/ROMs/ps2"',
                        f'write "{to_cyg(src_ps2)}" "{rname}"',
                        f'sif "{rname}" mode 0100664',
                        f'sif "{rname}" uid 1023',
                        f'sif "{rname}" gid 1023',
                        f'ea_set -f "{to_cyg(media_ctx)}" "{rname}" security.selinux',
                    ])
        if psp_roms:
            ensure_ud_dir(ucmds, ur, "/media/0/ROMs/psp")
            psp_ino = find_ino(ur, "/media/0/ROMs/psp")
            if psp_ino is not None:
                for old_name, _, _ in ur.list_dir(psp_ino):
                    if old_name not in (".", "..") and old_name not in psp_roms:
                        ucmds.append(f'rm "/media/0/ROMs/psp/{old_name}"')
            ucmds.append('cd "/media/0/ROMs/psp"')
            for rom_name, local_rom in sorted(psp_roms.items()):
                existing = find_ino(ur, f"/media/0/ROMs/psp/{rom_name}")
                if existing is not None:
                    if ext4_file_matches(f, 0, ur, existing, local_rom):
                        continue
                    ucmds.append(f'rm "{rom_name}"')
                ucmds.extend([
                    f'write "{to_cyg(local_rom)}" "{rom_name}"',
                    f'sif "{rom_name}" mode 0100664',
                    f'sif "{rom_name}" uid 1023',
                    f'sif "{rom_name}" gid 1023',
                    f'ea_set -f "{to_cyg(media_ctx)}" "{rom_name}" security.selinux',
                ])
        if psp_roms:
            for plat_name, local_rom in (("switch", SWITCH_ROM), ("wii", WII_ROM)):
                assert local_rom.is_file(), f"Missing {plat_name} ROM: {local_rom}"
                plat_dir = f"/media/0/ROMs/{plat_name}"
                ensure_ud_dir(ucmds, ur, plat_dir)
                p_ino = find_ino(ur, plat_dir)
                if p_ino is not None:
                    for old_name, _, _ in ur.list_dir(p_ino):
                        if old_name not in (".", "..") and old_name != local_rom.name:
                            ucmds.append(f'rm "{plat_dir}/{old_name}"')
                existing = find_ino(ur, f"{plat_dir}/{local_rom.name}")
                if existing is None or not ext4_file_matches(f, 0, ur, existing, local_rom):
                    if existing is not None:
                        ucmds.append(f'rm "{plat_dir}/{local_rom.name}"')
                    ucmds.extend([
                        f'cd "{plat_dir}"',
                        f'write "{to_cyg(local_rom)}" "{local_rom.name}"',
                        f'sif "{local_rom.name}" mode 0100664',
                        f'sif "{local_rom.name}" uid 1023',
                        f'sif "{local_rom.name}" gid 1023',
                        f'ea_set -f "{to_cyg(media_ctx)}" "{local_rom.name}" security.selinux',
                    ])
            from h700_share_extras import build_high_platform_assets_payload
            for local_p, remote_p in build_high_platform_assets_payload(img_work / "extras"):
                rdir, fname = remote_p.rsplit("/", 1)
                ensure_ud_dir(ucmds, ur, rdir)
                if find_ino(ur, remote_p) is not None:
                    ucmds.append(f'rm "{remote_p}"')
                ucmds.extend([
                    f'cd "{rdir}"',
                    f'write "{to_cyg(local_p)}" "{fname}"',
                    f'sif "{fname}" mode 0100664',
                    f'sif "{fname}" uid 1023',
                    f'sif "{fname}" gid 1023',
                    f'ea_set -f "{to_cyg(media_ctx)}" "{fname}" security.selinux',
                ])
    if ucmds:
        udbg = img_work / "userdata.debugfs"
        udbg.write_text("\n".join(ucmds) + "\n", encoding="utf-8")
        run_tool([DEBUGFS, "-w", "-f", to_cyg(udbg), to_cyg(ud_work)])
        if with_ps2:
            from h700_esde_game_library import reconcile_staged_userdata
            reconcile_staged_userdata(src_img, ud_work, img_work, ESDE_APK)
        run_tool([E2FSCK, "-f", "-n", to_cyg(ud_work)])
        write_slice_sparse(dst_img, UD_OFF, ud_work)

    return verify_and_publish_share(
        dst_img, release_img, esde_stats, removed_demos, psp_roms, compress_zip, t0,
        auto_shrink=auto_shrink, has_h700_release=has_h700_release, bound=bound,
        replace_existing=replace_existing,
    )


def verify_and_publish_share(
    dst_img: Path, release_img: Path, esde_stats: dict, removed_demos: int,
    psp_roms: dict[str, Path], compress_zip: bool, t0: float, *,
    auto_shrink: bool = True, has_h700_release: bool = False, bound=None, replace_existing=False,
) -> dict:
    name = release_img.name
    img_work = WORK / name
    Ext4Reader = reader_class()
    print(f"[5/5] Verifying readback & SHA-256...", flush=True)
    with dst_img.open("rb") as f:
        vr = Ext4Reader(f, VEN_OFF)
        assert find_ino(vr, "/preinstall/Home.apk") is not None, "Home.apk missing after write!"
        assert find_ino(vr, "/preinstall/ES-DE.apk") is not None, "ES-DE.apk missing after write!"
        assert find_ino(vr, "/preinstall/esde-appdata.tar.gz") is not None, "esde-appdata.tar.gz missing!"
        assert find_ino(vr, f"/preinstall/{FIRMWARE_ARCHIVE}") is not None, FIRMWARE_ARCHIVE
        assert find_ino(vr, "/preinstall/freedeck-coffee-1.7.7.apk") is None, "freedeck-coffee still present!"
        assert find_ino(vr, "/preinstall/freedeck-home.apk") is None, "freedeck-home still present!"
        if not has_h700_release:
            assert bool(find_ino(vr, "/preinstall/armsx2-nightly.apk")) == bool(psp_roms)
        ur = Ext4Reader(f, UD_OFF)
        assert find_ino(ur, "/media/0/Freedeck") is None, "/media/0/Freedeck still present!"
        assert find_ino(ur, "/media/0/ES-DE/settings/es_settings.xml") is not None, "es_settings.xml missing!"

        if psp_roms:
            psp_gamelist = find_ino(ur, "/media/0/ES-DE/gamelists/psp/gamelist.xml")
            assert psp_gamelist is not None
            psp_games = ET.fromstring(read_ext4_file(f, UD_OFF, ur, psp_gamelist))
            assert {f"./{rom}" for rom in psp_roms} <= {g.findtext("path") for g in psp_games}
            for rom_name, local_rom in psp_roms.items():
                ino = find_ino(ur, f"/media/0/ROMs/psp/{rom_name}")
                assert ino is not None, rom_name
                assert ur.inode_info(ino)[0] == local_rom.stat().st_size, rom_name
            for rom_name in PS2_ROMS:
                ino = find_ino(ur, f"/media/0/ROMs/ps2/{rom_name}")
                src_ps2 = PS2_SRC_DIR / rom_name
                if not src_ps2.exists():
                    src_ps2 = WORK / "ps2-roms" / rom_name
                assert ino and ur.inode_info(ino)[0] == src_ps2.stat().st_size, rom_name
        else:
            assert find_ino(ur, "/media/0/ROMs/psp") is None
            assert find_ino(ur, "/media/0/ROMs/ps2") is None
        if psp_roms:
            for plat_name, local_rom in (("switch", SWITCH_ROM), ("wii", WII_ROM)):
                ino = find_ino(ur, f"/media/0/ROMs/{plat_name}/{local_rom.name}")
                assert ino is not None and ur.inode_info(ino)[0] == local_rom.stat().st_size, local_rom.name

    resolved_work = img_work.resolve()
    owns_work = resolved_work.parent == WORK.resolve() and resolved_work.name == name
    if owns_work:
        # 镜像回读完成后释放分区副本，为 ZIP 留出空间。
        for temp_name in ("vendor.ext4", "userdata.ext4"):
            (resolved_work / temp_name).unlink(missing_ok=True)

    if auto_shrink:
        shrunk, old_sz, new_sz = shrink_userdata_image(dst_img, img_work)
        if shrunk:
            print(f"SHRINK {name}: {old_sz / (1024**3):.2f} GiB -> {new_sz / (1024**3):.2f} GiB", flush=True)

    zip_path = ESDE_STAGE_DIR / f"{name}.zip"
    zip_size = None
    if compress_zip:
        digest = hashlib.sha256()
        tmp_zip = img_work / f"{name}.zip"
        if tmp_zip.exists():
            tmp_zip.unlink()
        print(f"Compressing {dst_img.name} -> {zip_path.name}...", flush=True)
        with zipfile.ZipFile(
            tmp_zip,
            "w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=1,
            allowZip64=True,
        ) as zf:
            with dst_img.open("rb") as source, zf.open(name, "w", force_zip64=True) as entry:
                while block := source.read(CHUNK):
                    digest.update(block)
                    entry.write(block)
        with zipfile.ZipFile(tmp_zip) as zf:
            zipped_image = zf.getinfo(name)
            if zipped_image.file_size != dst_img.stat().st_size:
                raise RuntimeError(f"ZIP image size mismatch: {tmp_zip}")
            with zf.open(zipped_image) as archived_image:
                if hashlib.file_digest(archived_image, "sha256").digest() != digest.digest():
                    raise RuntimeError(f"ZIP image SHA-256 mismatch: {tmp_zip}")
        zip_size = tmp_zip.stat().st_size
    else:
        with dst_img.open("rb") as source:
            digest = hashlib.file_digest(source, "sha256")
    sha256 = digest.hexdigest()
    hash_file = img_work / f"{name}.sha256"
    hash_file.write_text(f"{sha256} *{name}\n", encoding="utf-8")

    release_img.parent.mkdir(parents=True, exist_ok=True)
    if dst_img.resolve() == release_img.resolve():
        pass
    elif dst_img.resolve().drive.lower() == release_img.resolve().drive.lower():
        if replace_existing:
            os.replace(dst_img, release_img)
        else:
            os.link(dst_img, release_img)
            dst_img.unlink()
    else:
        with tempfile.TemporaryDirectory(prefix=".share-publish-", dir=release_img.parent) as tmp:
            pending = Path(tmp)/name
            copy_sparse_image(dst_img, pending)
            with pending.open("rb") as f:
                if hashlib.file_digest(f, "sha256").hexdigest() != sha256:
                    raise ValueError("跨卷发布的镜像校验失败")
            if replace_existing:
                os.replace(pending, release_img)
            else:
                os.link(pending, release_img)
        dst_img.unlink(missing_ok=True)
    ESDE_STAGE_DIR.mkdir(parents=True, exist_ok=True)
    os.replace(hash_file, ESDE_STAGE_DIR / hash_file.name)
    if compress_zip:
        os.replace(tmp_zip, zip_path)
    if owns_work:
        shutil.rmtree(resolved_work)

    res = {
        "source_image_sha256": bound["source_image_sha256"] if bound else None,
        "image": str(release_img),
        "size": release_img.stat().st_size,
        "sha256": sha256,
        "removed_demos": removed_demos,
        "es_de": esde_stats,
        "zip": str(zip_path) if compress_zip else None,
        "zip_size": zip_size,
        "zip_image_sha256_verified": compress_zip,
        "elapsed_s": round(time.time() - t0, 1),
    }
    print(f"OK {name}: sha256={sha256} removed_demos={removed_demos} ({res['elapsed_s']}s)", flush=True)
    return res


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="构建 H700 ES-DE 整合镜像（在 output/ES-DE 生成并移至 E:\\Game\\GammaOS\\ES-DE）。")
    parser.add_argument("--images", nargs="*", default=["GammaOS-H700-rg35xxh.img"])
    parser.add_argument("--zip", action="store_true", help="是否额外生成 ZIP 压缩包（默认不压缩）")
    parser.add_argument("--no-zip", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--in-place", action="store_true", help="以成品目录中的现有镜像为底座重新构建")
    parser.add_argument("--replace-existing", action="store_true", help="回读合格后替换同名成品")
    parser.add_argument("--release", help="本次镜像签发编号")
    parser.add_argument("--overlay", type=Path, help="待与原底座重新核验的已签发载荷")
    parser.add_argument("--source-dir", type=Path, help="包含输入 .img 的目录")
    parser.add_argument("--image-dir", type=Path, default=SHARE_IMAGE_DIR, help="保存成品 .img 的目录")
    parser.add_argument("--lite-retroarch", action="store_true", help="预装 H700 轻量 RetroArch APK")
    parser.add_argument(
        "--auto-shrink",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="是否在打包前自动收缩 userdata 分区并截断尾部空白（默认开启）",
    )
    args = parser.parse_args(argv)

    retroarch = None
    if args.lite_retroarch:
        from build_h700_retroarch_lite import RA_APK, build_lite

        retroarch = WORK / "RetroArch-G-H700-Lite.apk"
        build_lite(RA_APK, retroarch)
    results = [build_share_image(name, compress_zip=bool(args.zip and not args.no_zip), in_place=args.in_place,
                                 source_dir=args.source_dir, image_dir=args.image_dir,
                                 prepared_retroarch=retroarch,
                                 auto_shrink=args.auto_shrink, release=args.release, overlay=args.overlay,
                                 replace_existing=args.replace_existing) for name in args.images]
    manifest = ROOT / "H700-SHARE-20261123.manifest.json"
    existing = {}
    if manifest.exists():
        try:
            for item in json.loads(manifest.read_text(encoding="utf-8")):
                existing[Path(item["image"]).name] = item
        except Exception:
            pass
    for item in results:
        existing[Path(item["image"]).name] = item
    merged = [existing[k] for k in sorted(existing)]
    manifest.write_text(json.dumps(merged, indent=2, ensure_ascii=False), encoding="utf-8")
    if retroarch is not None and retroarch.exists():
        retroarch.unlink(missing_ok=True)
    print(f"Manifest written: {manifest}", flush=True)


if __name__ == "__main__":
    main()
