"""将 FreeDeck Coffee 1.7.7、FreeDeck Home、RetroArch G v1.22.2 与系统/Swap 优化整合进 H700 全部 8 个 GammaOS 镜像。

策略（方案一）：
- boot ramdisk: 更新 grow/h700-initial-setup.sh，在首次开机完成：
  1. 安装 freedeck-coffee-1.7.7.apk (com.freedeck.android) 与适配 Coffee 的 freedeck-home.apk
  2. 仅禁用 com.magneticchen.daijishou/.activities.BootstrapActivity，禁用 setupwizard/tv.provision，设 FreeDeck Home 为默认桌面
  3. 安装 RetroArch G v1.22.2.apk，释放中文/无遮罩/H700 全键位/热键配置与 MSYH.TTF、.nomedia，备份着色器为 .bak
  4. 释放 FreeDeck 中文 profile (settings.json / cart-styles.json / display-names.json)
  5. 执行 1 GB 内存减负（禁用 com.aurora.store / com.android.se、零动画、Freezer、pm trim-caches 128M、创建 512 MB /data/swapfile、sysctl 与 drop_caches）
- vendor 分区（~1.89 GiB 空闲）:
  - /vendor/etc/init/free-swap.rc（开机自动 swapon /data/swapfile + VM 参数）
  - /vendor/usr/keylayout/Vendor_0001_Product_0001_Version_0100.kl（H700 日式布局）
  - /vendor/preinstall/*（APK 与预设压缩包）
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import shutil
import subprocess
import sys
import tarfile
import time
import zlib
from pathlib import Path

from build_h700_repaired_images import reader_class
from deploy_h700_bootfix import check_gpt
from fix_h700_boot_and_su_stub import (
    BOOT_OFF,
    BOOT_SIZE,
    CHUNK,
    CYG_BIN,
    DEBUGFS,
    E2FSCK,
    NEW_GROW_SH,
    dump_sparse_slice,
    find_ino,
    run_tool,
    to_cyg,
)

from h700_paths import OUTPUT_DIR, RESOURCES_DIR, ROOT, WORK_DIR
from lib import boot_tools as d2

try:
    import import_android_covers as iac  # optional external cover helper
except ImportError:
    iac = None

from gammaos_share_profile import is_demo_rom
from h700_bluetooth import build_bt_vendor_debugfs_cmds, enable_bluetooth_in_ramdisk
from h700_boot_selector import model_cmdline, uses_uboot_selector
from h700_common import is_no_stick_model
from h700_gamma_apps import build_gamma_apps_vendor_debugfs_cmds, patch_gamma_apps_init_sh
from h700_grow_userdata import apply_grow_userdata_ramdisk, optimize_setup_swap
from h700_image_shrink import shrink_userdata_image
from h700_magisk import apply_magisk_ramdisk, patch_magisk_init_sh
from bundled_emulators import PPSSPP_OPENGL, with_h700_emulators
from initial_media_volume import with_initial_media_volume
from h700_power_opt import build_power_opt_vendor_debugfs_cmds
from h700_share_input import (
    MODULE_PATH, PSP_PRESET, apply_native_input, configure_ppsspp_first_boot, native_input,
    ppsspp_preset, profile_for,
)

OUT_DIR = OUTPUT_DIR
FREEDECK_STAGE_DIR = OUTPUT_DIR / "FreeDeck"
WORK = WORK_DIR / "h700-freedeck-integration"

VEN_OFF = 8812232704
VEN_SIZE = 2147483648
UD_OFF = 10959716352
UD_SIZE = 15032385536

ROMS_SRC = RESOURCES_DIR / "roms"
ROM_DIR_MAP = {
    "FBNEO": ("fbneo", "arcade"),
    "FC": ("nes", "fc"),
    "GB": ("gb", "gb"),
    "GBA": ("gba", "gba"),
    "GBC": ("gbc", "gbc"),
    "PS": ("psx", "ps1"),
    "SFC": ("snes", "sfc"),
}

COVERS_SRC = RESOURCES_DIR / "covers"
RA_APK = RESOURCES_DIR / "emulators" / "RetroArch.apk"
COFFEE_APK = RESOURCES_DIR / "frontends" / "FreeDeck.apk"
HOME_APK = OUTPUT_DIR / "apps" / "Home.apk"
MT_APK = RESOURCES_DIR / "apps" / "MT-Manager.apk"
FONT_TTF = RESOURCES_DIR / "fonts" / "MSYH.TTF"
DISPLAY_NAMES_JSON = RESOURCES_DIR / "freedeck" / "display-names.json"

ALL_IMAGES = [
    "GammaOS-H700-rgsp.img",
    "GammaOS-H700-rg34xx.img",
    "GammaOS-H700-rg34xxsp.img",
    "GammaOS-H700-rg34xxsp-2GB.img",
    "GammaOS-H700-rg35xxh.img",
    "GammaOS-H700-rg35xxsp.img",
    "GammaOS-H700-rg28xx.img",
    "GammaOS-H700-rgcubexx.img",
]

OLD_FREEDECK_PREINSTALL = (
    "freedeck-tea-1.9.0-opt.apk",
    "freedeck-coffee-1.7.7.apk",
    "freedeck-coffee-1.8.3.apk",
    "freedeck-tea-1.8.6.apk",
    "freedeck-home.apk",
)
HEAVY_EMU_PREINSTALL = (
    "ppsspp.apk",
    "ppsspp-share-input.tar.xz",
    "armsx2-nightly.apk",
    "armsx2-appdata.tar.gz",
    "eden.apk",
    "dolphin.apk",
)
HEAVY_EMU_USERDATA_DIRS = (
    "/media/0/ROMs/psp",
    "/media/0/ROMs/ps2",
    "/media/0/ROMs/wii",
    "/media/0/ROMs/switch",
    "/media/0/PSP",
    "/media/0/Android/data/org.ppsspp.ppsspp",
    "/media/0/Android/data/com.armsx2.nightly",
    "/media/0/Android/data/dev.legacy.eden_emulator",
    "/media/0/Android/data/org.dolphinemu.mmjr",
)


def _collect_rm_dir_cmds(reader, path: str, out: list[str]) -> None:
    """Recursively append debugfs rm/rmdir commands to delete an ext4 directory."""
    ino = find_ino(reader, path)
    if ino is None:
        return
    for name, child_ino, ftype in reader.list_dir(ino):
        if name in (".", ".."):
            continue
        child_path = f"{path}/{name}"
        is_dir = (ftype == 2) or ((reader.read_inode(child_ino)[0] & 0xF000) == 0x4000)
        if is_dir:
            _collect_rm_dir_cmds(reader, child_path, out)
        else:
            out.append(f'cd "{path}"')
            out.append(f'rm "{name}"')
    parent, leaf = path.rsplit("/", 1)
    out.append(f'cd "{parent or "/"}"')
    out.append(f'rmdir "{leaf}"')


FREE_SWAP_RC = """on property:sys.boot_completed=1
    exec - root root -- /system/bin/swapon /data/swapfile
    write /proc/sys/vm/swappiness 60
    write /proc/sys/vm/vfs_cache_pressure 150
"""

H700_KEYLAYOUT = """# H700 keylayout (A=confirm, B=back, M=home)
key 304 BUTTON_A
key 305 BUTTON_B
key 307 BUTTON_X
key 306 BUTTON_Y
key 308 BUTTON_L1
key 309 BUTTON_R1
key 314 BUTTON_L2
key 315 BUTTON_R2
key 310 BUTTON_SELECT
key 311 BUTTON_START
key 312 BUTTON_MODE
key 317 BUTTON_THUMBL
key 318 BUTTON_THUMBR
key 114 VOLUME_DOWN
key 115 VOLUME_UP
axis 0x00 X
axis 0x01 Y
axis 0x02 Z
axis 0x07 RZ
axis 0x10 HAT_X
axis 0x11 HAT_Y
"""

RA_FONT_DEVICE = '"/storage/emulated/0/Android/data/com.retroarch.aarch64/files/MSYH.TTF"'

MAIN_CFG_LINES = {
    "video_driver": '"gl"',
    "audio_driver": '"opensl"',
    "input_driver": '"android"',
    "libretro_directory": '"/data/user/0/com.retroarch.aarch64/cores/"',
    "assets_directory": '"/data/user/0/com.retroarch.aarch64/assets"',
    "system_directory": '"/storage/emulated/0/RetroArch/system"',
    "bundle_assets_extract_enable": '"false"',
    "user_language": '"12"',
    "menu_driver": '"ozone"',
    "ozone_font": RA_FONT_DEVICE,
    "menu_font_path": RA_FONT_DEVICE,
    "video_font_path": RA_FONT_DEVICE,
    "input_overlay_enable": '"false"',
    "input_overlay": '"nul"',
    "input_overlay_hide_in_menu": '"true"',
    "video_threaded": '"true"',
    "video_shader_enable": '"false"',
    "run_ahead_enabled": '"false"',
    "run_ahead_secondary_instance": '"false"',
    "rewind_enable": '"false"',
    "autosave_interval": '"0"',
    "input_autodetect_enable": '"false"',
    "input_joypad_driver": '"android"',
    "input_player1_joypad_index": '"0"',
    "input_player1_a_btn": '"96"',
    "input_player1_b_btn": '"97"',
    "input_player1_x_btn": '"99"',
    "input_player1_y_btn": '"100"',
    "input_player1_l_btn": '"102"',
    "input_player1_r_btn": '"103"',
    "input_player1_l2_btn": '"104"',
    "input_player1_r2_btn": '"105"',
    "input_player1_select_btn": '"109"',
    "input_player1_start_btn": '"108"',
    "input_player1_up_btn": '"h0up"',
    "input_player1_down_btn": '"h0down"',
    "input_player1_left_btn": '"h0left"',
    "input_player1_right_btn": '"h0right"',
    "input_enable_hotkey_btn": '"nul"',
    "input_load_state_btn": '"nul"',
    "input_save_state_btn": '"nul"',
    "input_exit_emulator_btn": '"nul"',
    "input_menu_toggle_btn": '"110"',
    "input_menu_toggle_gamepad_combo": '"4"',
    "menu_swap_ok_cancel_buttons": '"false"',
    "cheevos_leaderboards_enable": '"false"',
}

CORE_CFG_LINES = {
    "input_overlay_enable": '"false"',
    "input_overlay": '"nul"',
    "input_overlay_hide_in_menu": '"true"',
    "video_threaded": '"true"',
    "video_shader_enable": '"false"',
    "run_ahead_enabled": '"false"',
    "input_autodetect_enable": '"false"',
    "input_player1_joypad_index": '"0"',
    "input_player1_a_btn": '"96"',
    "input_player1_b_btn": '"97"',
    "input_player1_x_btn": '"99"',
    "input_player1_y_btn": '"100"',
    "input_player1_l_btn": '"102"',
    "input_player1_r_btn": '"103"',
    "input_player1_l2_btn": '"104"',
    "input_player1_r2_btn": '"105"',
    "input_player1_select_btn": '"109"',
    "input_player1_start_btn": '"108"',
    "input_player1_up_btn": '"h0up"',
    "input_player1_down_btn": '"h0down"',
    "input_player1_left_btn": '"h0left"',
    "input_player1_right_btn": '"h0right"',
    "menu_swap_ok_cancel_buttons": '"false"',
}

CORE_NAMES = (
    "mGBA",
    "Snes9x",
    "gpSP",
    "ParaLLEl N64",
    "Snes9x 2010",
    "SMS Plus GX",
)

H700_INITIAL_SETUP_SH = r"""#!/system/bin/sh
# 离线、可重试初始化：FreeDeck Coffee 1.7.7 + FreeDeck Home + RetroArch G v1.22.2 + 1 GB 内存优化。
STATE=/data/free-persist/h700-initial-setup
STAGE=/data/local/tmp/h700-initial-staging
LOG=/data/local/tmp/H700_INITIAL_SETUP.log
PRE=/vendor/preinstall
mkdir -p "$STATE" "$STAGE"
umask 077
exec >>"$LOG" 2>&1
echo "===== H700 FreeDeck initialization $(date) ====="
LOCK="$STATE/lock"
if ! mkdir "$LOCK" 2>/dev/null; then
    OLD_PID=$(cat "$LOCK/pid" 2>/dev/null)
    case "$OLD_PID" in
        ''|*[!0-9]*) ;;
        *)
            if [ "$OLD_PID" != "$$" ] && kill -0 "$OLD_PID" 2>/dev/null &&
               tr '\000' ' ' < "/proc/$OLD_PID/cmdline" | grep -Eq 'h700-initial-setup.sh|/system/bin/setup.sh'; then
                exit 0
            fi
            ;;
    esac
    rm -f "$LOCK/pid"
    rmdir "$LOCK" 2>/dev/null || exit 1
    mkdir "$LOCK" || exit 1
fi
echo "$$" > "$LOCK/pid"
trap 'rm -f "$LOCK/pid"; rmdir "$LOCK" 2>/dev/null' EXIT

fail() {
    echo "FAILED: $*"
    printf '%s\n' "$*" > "$STATE/last-error"
    sync
    exit 1
}

status() {
    echo "$(date) $*"
    cmd notification post -t 'GammaOS 初始化' h700_setup "$*" >/dev/null 2>&1 || true
}

installed() {
    pm path --user 0 "$1" 2>/dev/null | grep -q '^package:'
}

verify_packages() {
    for VERIFY_PKG in com.freedeck.android.tea local.gamma.freedeckhome com.magneticchen.daijishou \
        com.mixplorer bin.mt.plus com.flycast.emulator org.mupen64plusae.v3.fzurita org.ppsspp.ppsspp \
        com.dsemu.drastic com.retroarch.aarch64 com.gammaos.displayloading \
        bellavita.toast com.google.android.inputmethod.latin; do
        installed "$VERIFY_PKG" || return 1
    done
}

usable_home() {
    case "$1" in
        *FallbackHome*|*ResolverActivity*|*setupwizard*|*tv.provision*) return 1 ;;
        */*) return 0 ;;
        *) return 1 ;;
    esac
}

install_single() {
    PKG=$1
    APK=$2
    if installed "$PKG"; then
        echo "Present: $PKG"
        return 0
    fi
    [ -r "$APK" ] || fail "Missing bundled APK: $APK"
    status "正在安装 $PKG"
    pm install -r --user 0 "$APK" || fail "APK install failed: $PKG"
    installed "$PKG" || fail "APK not registered: $PKG"
    touch "$STATE/fresh.$PKG"
}

install_splits() {
    PKG=$1
    shift
    SESSION_OUTPUT=$(pm install-create -r --user 0 2>&1) || fail "Unable to create install session: $PKG"
    echo "$SESSION_OUTPUT"
    SESSION=${SESSION_OUTPUT##*[}
    SESSION=${SESSION%%]*}
    case "$SESSION" in ''|*[!0-9]*) fail "Invalid install session: $PKG" ;; esac
    for SPLIT in "$@"; do
        if ! pm install-write "$SESSION" "$(basename "$SPLIT")" "$SPLIT"; then
            pm install-abandon "$SESSION" || true
            fail "Split write failed: $PKG"
        fi
    done
    if ! pm install-commit "$SESSION"; then
        pm install-abandon "$SESSION" || true
        fail "Split commit failed: $PKG"
    fi
    installed "$PKG" || fail "Split package is not registered: $PKG"
    touch "$STATE/fresh.$PKG"
}

merge_config() {
    PKG=$1
    ARCHIVE=$2
    [ -f "$STATE/fresh.$PKG" ] || return 0
    [ ! -f "$STATE/config.$PKG.done" ] || return 0
    DEST="$STAGE/config-$PKG"
    mkdir -p "$DEST"
    case "$ARCHIVE" in
        *.tar.xz) tar -xJf "$ARCHIVE" -C "$DEST" ;;
        *.tar.gz) tar -xzf "$ARCHIVE" -C "$DEST" ;;
        *) fail "Unsupported preset archive: $ARCHIVE" ;;
    esac || fail "Preset extraction failed: $PKG"
    SOURCE="$DEST/data/data/$PKG"
    TARGET="/data/user/0/$PKG"
    if [ -d "$SOURCE" ] && [ -d "$TARGET" ]; then
        OWNER=$(stat -c '%u:%g' "$TARGET") || fail "App owner unavailable: $PKG"
        for PART in files databases shared_prefs assets autoconfig database filters info overlays shaders; do
            if [ -d "$SOURCE/$PART" ]; then
                mkdir -p "$TARGET/$PART"
                cp -an "$SOURCE/$PART/." "$TARGET/$PART/" || fail "Preset merge failed: $PKG/$PART"
            fi
        done
        chown -R "$OWNER" "$TARGET" || fail "Preset ownership failed: $PKG"
        restorecon -RF "$TARGET" || true
    fi
    if [ -d "$DEST/sdcard" ]; then
        mkdir -p /sdcard
        cp -an "$DEST/sdcard/." /sdcard/ || fail "External preset merge failed: $PKG"
    fi
    touch "$STATE/config.$PKG.done"
}

READY=0
for ATTEMPT in $(seq 1 120); do
    if [ "$(settings get secure user_setup_complete)" = 1 ] &&
       [ "$(settings get global device_provisioned)" = 1 ]; then
        READY=1
        break
    fi
    sleep 5
done
[ "$READY" = 1 ] || fail 'Welcome setup is not complete; retry on next boot'
HOME_NOW=$(cmd package resolve-activity --brief --user 0 -a android.intent.action.MAIN -c android.intent.category.HOME 2>/dev/null | tail -n 1)
if [ -f "$STATE/complete" ] && verify_packages && usable_home "$HOME_NOW"; then
    echo 'Already complete; all bundled packages and home verified'
    exit 0
fi

# 1. 先安装 Daijisho 并在初始化期间临时承接桌面，待全部应用与配置就绪后再切换到 FreeDeck
if ! installed com.magneticchen.daijishou; then
    status '正在准备基础组件，请稍候'
    mkdir -p "$STAGE/launcher"
    tar -xzf /system/etc/daijisho_408.tar.gz -C "$STAGE/launcher" \
        daijisho_408/com.magneticchen.daijishou.apk \
        daijisho_408/config.arm64_v8a.apk \
        daijisho_408/config.mdpi.apk \
        daijisho_408/config.en.apk || fail 'Launcher extraction failed'
    install_splits com.magneticchen.daijishou \
        "$STAGE/launcher/daijisho_408/com.magneticchen.daijishou.apk" \
        "$STAGE/launcher/daijisho_408/config.arm64_v8a.apk" \
        "$STAGE/launcher/daijisho_408/config.mdpi.apk" \
        "$STAGE/launcher/daijisho_408/config.en.apk"
    touch "$STATE/fresh.com.magneticchen.daijishou"
fi
merge_config com.magneticchen.daijishou /system/etc/daijisho.tar.xz
pm enable --user 0 com.magneticchen.daijishou || true

# 2. 安装 FreeDeck Tea 1.9.0 优化版（SQLite 缓存 + 目录 mtime 快扫 + 内部 profile + 2000ms 防抖）与 FreeDeck Home，并写入配置与离线封面索引（暂不启动）
install_single com.freedeck.android.tea "$PRE/freedeck-tea-1.9.0.apk"
install_single local.gamma.freedeckhome "$PRE/Home.apk"
am force-stop com.freedeck.android.tea || true
appops set com.freedeck.android.tea MANAGE_EXTERNAL_STORAGE allow || true
pm grant com.freedeck.android.tea android.permission.READ_EXTERNAL_STORAGE || true
pm grant com.freedeck.android.tea android.permission.WRITE_EXTERNAL_STORAGE || true
merge_config com.freedeck.android.tea "$PRE/freedeck-appdata.tar.gz"

if [ ! -f "$STATE/freedeck_profile.done" ]; then
    mkdir -p /sdcard/Freedeck/profile /sdcard/Freedeck/artwork/custom
    tar -xzf "$PRE/freedeck-profile.tar.gz" -C /sdcard/Freedeck || fail 'FreeDeck profile extraction failed'
    for MDIR in /data/media/0/ROMs /data/media/0/Freedeck; do
        if [ -d "$MDIR" ]; then
            chown -R 1023:1023 "$MDIR" || true
            restorecon -RF "$MDIR" || true
        fi
    done
    touch "$STATE/freedeck_profile.done"
fi
status 'FreeDeck 配置与封面已就绪，正在安装模拟器与系统优化'

# 2. 其余模拟器与 RetroArch G v1.22.2
install_single com.mixplorer /system/etc/MiXplorer_v6.64.3-API29_B23090720.apk
install_single bin.mt.plus "$PRE/mt-manager.apk"
appops set bin.mt.plus MANAGE_EXTERNAL_STORAGE allow || true
pm grant bin.mt.plus android.permission.READ_EXTERNAL_STORAGE || true
pm grant bin.mt.plus android.permission.WRITE_EXTERNAL_STORAGE || true
install_single com.flycast.emulator /system/etc/flycast-release.apk
merge_config com.flycast.emulator /system/etc/flycast.tar.xz
install_single org.mupen64plusae.v3.fzurita /system/etc/mupen64plusae_3.0.335.apk
merge_config org.mupen64plusae.v3.fzurita /system/etc/mupen64plusae.tar.gz
install_single org.ppsspp.ppsspp /system/etc/ppsspp_1.18.1.apk
merge_config org.ppsspp.ppsspp /system/etc/ppsspp.tar.xz
install_single com.dsemu.drastic /system/etc/drastic_r2.6.0.4a.apk
merge_config com.dsemu.drastic /system/etc/drastic.tar.gz

install_single com.retroarch.aarch64 "$PRE/RetroArch_G_v1.22.2.apk"
appops set com.retroarch.aarch64 READ_EXTERNAL_STORAGE allow || true
appops set com.retroarch.aarch64 WRITE_EXTERNAL_STORAGE allow || true
appops set com.retroarch.aarch64 MANAGE_EXTERNAL_STORAGE allow || true

if [ ! -f "$STATE/ra_base.done" ] && [ -f /system/etc/retroarch.tar.xz ]; then
    touch "$STATE/fresh.com.retroarch.aarch64"
    merge_config com.retroarch.aarch64 /system/etc/retroarch.tar.xz
    touch "$STATE/ra_base.done"
fi

if [ ! -f "$STATE/ra_cores.done" ] && [ -f "$PRE/RetroArch_G_v1.22.2.apk" ]; then
    mkdir -p /data/user/0/com.retroarch.aarch64/cores "$STAGE/ra_cores"
    unzip -qo "$PRE/RetroArch_G_v1.22.2.apk" 'assets/cores/*.so' -d "$STAGE/ra_cores" || true
    if [ -d "$STAGE/ra_cores/assets/cores" ]; then
        mv -f "$STAGE/ra_cores/assets/cores"/*.so /data/user/0/com.retroarch.aarch64/cores/ || fail 'Install RetroArch cores failed'
        chmod 755 /data/user/0/com.retroarch.aarch64/cores/*.so || true
        RA_OWNER=$(stat -c '%u:%g' /data/user/0/com.retroarch.aarch64 2>/dev/null || echo '')
        [ -n "$RA_OWNER" ] && chown -R "$RA_OWNER" /data/user/0/com.retroarch.aarch64/cores || true
        restorecon -RF /data/user/0/com.retroarch.aarch64/cores || true
    fi
    touch "$STATE/ra_cores.done"
fi

if [ ! -f "$STATE/ra_freedeck.done" ]; then
    mkdir -p /sdcard/RetroArch /sdcard/Android/data/com.retroarch.aarch64/files
    cp -f "$PRE/MSYH.TTF" /sdcard/Android/data/com.retroarch.aarch64/files/MSYH.TTF || fail 'Copy MSYH.TTF failed'
    tar -xzf "$PRE/ra-presets.tar.gz" -C /sdcard/RetroArch || fail 'Extract ra-presets failed'
    RA_CFG=/sdcard/Android/data/com.retroarch.aarch64/files/retroarch.cfg
    if [ -s "$RA_CFG" ]; then
        while IFS=' =' read -r RA_KEY RA_VALUE; do
            [ -n "$RA_KEY" ] || continue
            printf '^[[:space:]]*%s[[:space:]]*=\n' "$RA_KEY"
        done < /sdcard/RetroArch/retroarch.cfg > "$STAGE/ra_keys"
        grep -Ev -f "$STAGE/ra_keys" "$RA_CFG" > "$STAGE/retroarch.cfg.merged" || [ "$?" -le 1 ] || fail 'Filter retroarch.cfg failed'
        cat /sdcard/RetroArch/retroarch.cfg >> "$STAGE/retroarch.cfg.merged" || fail 'Merge retroarch.cfg failed'
        cp -f "$STAGE/retroarch.cfg.merged" "$RA_CFG" || fail 'Write retroarch.cfg failed'
        cp -f "$RA_CFG" /sdcard/RetroArch/retroarch.cfg || true
        rm -f "$STAGE/ra_keys" "$STAGE/retroarch.cfg.merged"
    else
        cp -f /sdcard/RetroArch/retroarch.cfg "$RA_CFG" || fail 'Copy retroarch.cfg failed'
    fi
    for S in /sdcard/RetroArch/config/mGBA/mGBA.slangp \
             /sdcard/RetroArch/config/Snes9x/Snes9x.slangp \
             "/sdcard/RetroArch/config/ParaLLEl N64/ParaLLEl N64.glslp" \
             /sdcard/RetroArch/config/SwanStation/SwanStation.slangp; do
        [ -f "$S" ] && mv "$S" "$S.bak" || true
    done
    touch "$STATE/ra_freedeck.done"
fi

install_single com.gammaos.displayloading /system/etc/gammaos-displayloading.apk
install_single bellavita.toast /system/etc/Toast.apk

if ! installed com.google.android.inputmethod.latin; then
    status '正在安装备用输入法'
    mkdir -p "$STAGE/keyboard"
    tar -xzf /system/etc/gboard.tar.gz -C "$STAGE/keyboard" \
        sdcard/gboard/base.apk sdcard/gboard/split_config.tvdpi.apk || fail 'Keyboard extraction failed'
    install_splits com.google.android.inputmethod.latin "$STAGE/keyboard/sdcard/gboard/base.apk" \
        "$STAGE/keyboard/sdcard/gboard/split_config.tvdpi.apk"
fi
IME=$(ime list -s | grep '^com.android.inputmethod.leanback/' | head -n 1)
[ -n "$IME" ] || fail 'TV keyboard component is unavailable'
ime enable --user 0 "$IME" || fail 'Unable to enable TV keyboard'
ime set --user 0 "$IME" || fail 'Unable to select TV keyboard'

if [ ! -f "$STATE/media_perms.done" ]; then
    for MDIR in /data/media/0/ROMs /data/media/0/Freedeck; do
        if [ -d "$MDIR" ]; then
            chown -R 1023:1023 "$MDIR" || true
            restorecon -RF "$MDIR" || true
        fi
    done
    touch "$STATE/media_perms.done"
fi

for PKG in org.ppsspp.ppsspp com.retroarch.aarch64; do
    pm grant "$PKG" android.permission.READ_EXTERNAL_STORAGE || true
    pm grant "$PKG" android.permission.WRITE_EXTERNAL_STORAGE || true
done
pm grant org.mupen64plusae.v3.fzurita android.permission.POST_NOTIFICATIONS || true
pm grant bellavita.toast android.permission.POST_NOTIFICATIONS || true

# 3. 系统与 1 GB 内存优化
if [ ! -f "$STATE/sys_opt.done" ]; then
    pm disable-user --user 0 com.aurora.store || true
    pm disable-user --user 0 com.android.se || true
    settings put global window_animation_scale 0 || true
    settings put global transition_animation_scale 0 || true
    settings put global animator_duration_scale 0 || true
    settings put global development_settings_enabled 1 || true
    settings put global adb_enabled 1 || true
    setprop persist.sys.usb.config mtp,adb || true
    device_config put activity_manager_native_boot use_freezer true || true
    pm trim-caches 128M || true
    if [ ! -f /data/swapfile ]; then
        AVAIL_KB=$(df -k /data | tail -n 1 | awk '{print $4}')
        case "$AVAIL_KB" in
            ''|*[!0-9]*) AVAIL_KB=0 ;;
        esac
        SWAP_MB=0
        if [ "$AVAIL_KB" -ge 2621440 ]; then
            SWAP_MB=2048
        elif [ "$AVAIL_KB" -ge 1310720 ]; then
            SWAP_MB=1024
        fi
        if [ "$SWAP_MB" -gt 0 ]; then
            dd if=/dev/zero of=/data/swapfile bs=1048576 count="$SWAP_MB" &&
                chmod 600 /data/swapfile &&
                mkswap /data/swapfile &&
                swapon /data/swapfile || true
        fi
    fi
    sysctl -w vm.swappiness=60 vm.vfs_cache_pressure=150 || true
    am force-stop com.android.tv.settings || true
    am force-stop com.android.providers.media.module || true
    am force-stop com.magneticchen.daijishou || true
    sync
    echo 3 > /proc/sys/vm/drop_caches || true
    touch "$STATE/sys_opt.done"
fi

verify_packages || fail "Final package verification failed: $VERIFY_PKG"
# 4. 全部安装与配置完成后，统一切换默认桌面为 FreeDeck 并拉起
pm disable com.magneticchen.daijishou/.activities.BootstrapActivity || true
pm disable-user --user 0 org.lineageos.setupwizard || true
pm disable-user --user 0 com.android.tv.provision || true
cmd package set-home-activity --user 0 local.gamma.freedeckhome/.HomeActivity || fail 'Unable to set FreeDeck Home'
am force-stop com.magneticchen.daijishou || true
HOME_NOW=$(cmd package resolve-activity --brief --user 0 -a android.intent.action.MAIN -c android.intent.category.HOME 2>/dev/null | tail -n 1)
usable_home "$HOME_NOW" || fail 'No usable home after installation'
mkdir -p /data/setupcompleted
date > "$STATE/complete"
rm -f "$STATE/last-error"
am start --user 0 -a android.intent.action.MAIN -c android.intent.category.HOME || true
status 'GammaOS + FreeDeck 初始化完成'
sync
"""


def build_ra_presets_tar(dst: Path) -> None:
    """Create ra-presets.tar.gz containing retroarch.cfg, 6 core cfgs, and .nomedia."""
    main_cfg = "\n".join(f"{k} = {v}" for k, v in MAIN_CFG_LINES.items()) + "\n"
    core_cfg = "\n".join(f"{k} = {v}" for k, v in CORE_CFG_LINES.items()) + "\n"
    with tarfile.open(dst, "w:gz") as tf:
        for rel, content in [
            ("retroarch.cfg", main_cfg.encode("utf-8")),
            (".nomedia", b""),
            *[
                (f"config/{core}/{core}.cfg", core_cfg.encode("utf-8"))
                for core in CORE_NAMES
            ],
        ]:
            info = tarfile.TarInfo(rel)
            info.size = len(content)
            info.mode = 0o644
            tf.addfile(info, io.BytesIO(content))


def _encode_varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        if n:
            out.append(b | 0x80)
        else:
            out.append(b)
            break
    return bytes(out)


def _encode_ld(field_num: int, data: bytes) -> bytes:
    tag = (field_num << 3) | 2
    return _encode_varint(tag) + _encode_varint(len(data)) + data


def encode_preferences_pb(prefs: dict[str, bool | int | str]) -> bytes:
    out = bytearray()
    for k, v in prefs.items():
        if isinstance(v, bool):
            val_bytes = bytes([0x08, 0x01 if v else 0x00])
        elif isinstance(v, int):
            val_bytes = bytes([0x18]) + _encode_varint(v)
        elif isinstance(v, str):
            val_bytes = _encode_ld(5, v.encode("utf-8"))
        else:
            raise TypeError(type(v))
        entry = _encode_ld(1, k.encode("utf-8")) + _encode_ld(2, val_bytes)
        out.extend(_encode_ld(1, entry))
    return bytes(out)


def build_freedeck_appdata_tar(dst: Path) -> None:
    """Create freedeck-appdata.tar.gz containing DataStore preferences_pb and SharedPreferences."""
    pb = encode_preferences_pb(
        {
            "setup_done": True,
            "install_folder_uri": "/storage/emulated/0/Freedeck",
            "download_folder_uri": "/storage/emulated/0/Freedeck/downloads",
            "emulator_folder_uri": "/storage/emulated/0/ROMs",
            "library_layout": "CAROUSEL",
            "library_installed_first": True,
            "prefer_es_de_artwork": False,
            "sticker_scraping": False,
            "rom_folder_fbneo": "/storage/emulated/0/ROMs/fbneo",
            "rom_folder_fc": "/storage/emulated/0/ROMs/nes",
            "rom_folder_gb": "/storage/emulated/0/ROMs/gb",
            "rom_folder_gba": "/storage/emulated/0/ROMs/gba",
            "rom_folder_gbc": "/storage/emulated/0/ROMs/gbc",
            "rom_folder_ps1": "/storage/emulated/0/ROMs/psx",
            "rom_folder_sfc": "/storage/emulated/0/ROMs/snes",
        }
    )
    app_prefs_xml = (
        "<?xml version='1.0' encoding='utf-8' standalone='yes' ?>\n"
        "<map>\n"
        '    <string name="language">zh</string>\n'
        "</map>\n"
    ).encode("utf-8")
    scrape_xml = (
        "<?xml version='1.0' encoding='utf-8' standalone='yes' ?>\n"
        "<map>\n"
        '    <int name="matching_version" value="14" />\n'
        '    <boolean name="screenscraper_box_1" value="true" />\n'
        '    <boolean name="stickers_enabled_4" value="true" />\n'
        '    <boolean name="asia_stickers_1" value="true" />\n'
        '    <boolean name="psv_covers_1" value="true" />\n'
        '    <boolean name="psv_stickers_2" value="true" />\n'
        '    <boolean name="arcade_screens_1" value="true" />\n'
        '    <boolean name="original_rom_stickers_1" value="true" />\n'
        "</map>\n"
    ).encode("utf-8")
    with tarfile.open(dst, "w:gz") as tf:
        for rel, content in (
            ("data/data/com.freedeck.android.tea/files/datastore/freedeck_settings.preferences_pb", pb),
            ("data/data/com.freedeck.android.tea/shared_prefs/app_prefs.xml", app_prefs_xml),
            ("data/data/com.freedeck.android.tea/shared_prefs/scrape.xml", scrape_xml),
        ):
            info = tarfile.TarInfo(rel)
            info.size = len(content)
            info.mode = 0o600
            tf.addfile(info, io.BytesIO(content))


def build_slim_scrapes_data() -> tuple[bytes, set[str], int]:
    """Build slimmed scrapes.json bytes (retaining all matching catalog/ome/local keys) and needed artwork paths."""
    donor_file = next(
        (sc for sc in (COVERS_SRC / "profile" / "scrapes.json", COVERS_SRC / "scrapes.json") if sc.exists()),
        None,
    )
    assert donor_file is not None, f"Missing donor scrapes.json under {COVERS_SRC}"
    donor_doc = json.loads(donor_file.read_text("utf-8"))
    donor_results = donor_doc.get("results", {})
    donor_state = donor_doc.get("state") or {
        "matching_version": 14,
        "screenscraper_box_1": True,
        "stickers_enabled_4": True,
        "asia_stickers_1": True,
        "psv_covers_1": True,
        "psv_stickers_2": True,
        "arcade_screens_1": True,
        "original_rom_stickers_1": True,
    }
    aliases = iac.build_alias_map(donor_results, COVERS_SRC)

    now_ms = int(time.time() * 1000)
    prefix = "file:///storage/emulated/0/Freedeck/artwork/"
    needed_rel: set[str] = set()
    rom_norms: set[str] = set()
    merged: dict[str, dict] = dict(donor_results)

    for src_folder, (_dst_folder, plat) in ROM_DIR_MAP.items():
        folder_path = ROMS_SRC / src_folder
        assert folder_path.is_dir(), f"Missing ROM folder: {folder_path}"
        for rom_file in sorted(folder_path.iterdir()):
            if not rom_file.is_file():
                continue
            nn = iac.norm_name(rom_file.name)
            if nn:
                rom_norms.add(nn)
            lkey = f"local:{plat}:{rom_file.name}"
            matched = merged.get(lkey) or iac.resolve_key(lkey, donor_results, aliases)
            if matched:
                row = dict(matched)
                merged[lkey] = row
                merged[f"local:{plat}@{plat}:{rom_file.name}"] = row
                if plat == "fc":
                    merged[f"local:nes:{rom_file.name}"] = row
                    merged[f"local:nes@nes:{rom_file.name}"] = row
                    merged[f"local:nes@fc:{rom_file.name}"] = row
                elif plat == "sfc":
                    merged[f"local:snes:{rom_file.name}"] = row
                    merged[f"local:snes@snes:{rom_file.name}"] = row
                    merged[f"local:snes@sfc:{rom_file.name}"] = row
                elif plat == "ps1":
                    merged[f"local:psx:{rom_file.name}"] = row
                    merged[f"local:psx@psx:{rom_file.name}"] = row
                    merged[f"local:psx@ps1:{rom_file.name}"] = row
                elif plat == "arcade":
                    merged[f"local:fbneo:{rom_file.name}"] = row
                    merged[f"local:fbneo@fbneo:{rom_file.name}"] = row
                    merged[f"local:fbneo@arcade:{rom_file.name}"] = row
                for fld in ("cover_url", "sticker_url", "sticker_url_asia", "snap_url", "marquee_url", "logo_url"):
                    val = str(row.get(fld, ""))
                    if val.startswith(prefix):
                        needed_rel.add(val[len(prefix):])

    slim_results: dict[str, dict] = {}
    for k, v in merged.items():
        if not isinstance(v, dict) or v.get("method") == "miss":
            continue
        kn = iac.norm_name(k.split("/")[-1].split(":")[-1])
        vn = iac.norm_name(str(v.get("name", "")))
        has_art = any(
            str(v.get(fld, "")).startswith(prefix) and str(v.get(fld, ""))[len(prefix):] in needed_rel
            for fld in ("cover_url", "sticker_url", "sticker_url_asia")
        )
        if kn in rom_norms or vn in rom_norms or has_art:
            row = dict(v)
            row["attempted_at_ms"] = now_ms
            row["sticker_retry_at_ms"] = 0
            if row.get("sticker_url") or row.get("cover_url"):
                if row.get("sticker_state") in ("legacy", "retry", "quota", "off", "", None):
                    row["sticker_state"] = "found" if row.get("sticker_url") else "none"
            slim_results[k] = row

    scrapes_bytes = json.dumps(
        {
            "schema": 1,
            "updated_at_ms": now_ms,
            "results": slim_results,
            "state": donor_state,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    return scrapes_bytes, needed_rel, len(slim_results)


DEFAULT_ANDROID_TAB_APPS = [
    "com.mixplorer",
    "com.aiwu.market",
    "com.topjohnwu.magisk",
    "local.gamma.freedeckhome",
    "com.retroarch.aarch64",
    "com.dsemu.drastic",
    "com.flycast.emulator",
    "org.mupen64plusae.v3.fzurita",
    "com.android.tv.settings",
]


def build_freedeck_profile_tar(
    dst: Path,
    scrapes_bytes: bytes,
    *,
    android_tab: bool = True,
    android_apps: list[str] | None = None,
) -> None:
    """Create freedeck-profile.tar.gz extracting into /sdcard/Freedeck/ (profile/* + artwork/custom/*)."""
    now_ms = int(time.time() * 1000)
    resolved_android_apps = (DEFAULT_ANDROID_TAB_APPS if android_apps is None else android_apps) if android_tab else []
    settings = json.dumps(
        {
            "install_folder": "/storage/emulated/0/Freedeck",
            "rom_root": "/storage/emulated/0/ROMs",
            "rom_folders": {
                "fbneo": "/storage/emulated/0/ROMs/fbneo",
                "fc": "/storage/emulated/0/ROMs/nes",
                "gb": "/storage/emulated/0/ROMs/gb",
                "gba": "/storage/emulated/0/ROMs/gba",
                "gbc": "/storage/emulated/0/ROMs/gbc",
                "ps1": "/storage/emulated/0/ROMs/psx",
                "sfc": "/storage/emulated/0/ROMs/snes",
            },
            "library_layout": "CAROUSEL",
            "library_installed_first": True,
            "prefer_es_de_artwork": False,
            "sticker_scraping": False,
            "setup_done": True,
            "android_tab": android_tab,
            "android_apps": resolved_android_apps,
            "custom_tabs": [],
            "schema": 1,
            "updated_at_ms": now_ms,
            "language": "zh",
        },
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    cart_styles = json.dumps(
        {
            "styles": {
                "console:nes": f"fc@{now_ms}",
                "console:snes": f"sfc@{now_ms}",
            },
            "schema": 1,
            "updated_at_ms": now_ms,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    display_names = DISPLAY_NAMES_JSON.read_bytes()

    art_dir = COVERS_SRC / "artwork"
    avail = {f.name: f for f in art_dir.rglob("*") if f.is_file()}
    rom_norms = {
        iac.norm_name(f.name)
        for src_folder in ROM_DIR_MAP
        for f in (ROMS_SRC / src_folder).iterdir()
        if f.is_file()
    }
    custom_entries: list[tuple[str, bytes]] = []
    custom_art_files: dict[str, Path] = {}
    for prof_name, field_name in (("custom-covers.json", "covers"), ("custom-labels.json", "labels")):
        donor_prof = COVERS_SRC / "profile" / prof_name
        if not donor_prof.exists():
            continue
        donor_obj = json.loads(donor_prof.read_text("utf-8"))
        donor_map = donor_obj.get(field_name, {})
        matched_map = {
            k: fname
            for k, fname in donor_map.items()
            if iac.norm_name(k.split("/")[-1].split(":")[-1]) in rom_norms and fname in avail
        }
        for fname in matched_map.values():
            custom_art_files[fname] = avail[fname]
        custom_entries.append(
            (
                f"profile/{prof_name}",
                json.dumps(
                    {"schema": 1, field_name: matched_map, "updated_at_ms": now_ms},
                    ensure_ascii=False,
                    separators=(",", ":"),
                ).encode("utf-8"),
            )
        )

    with tarfile.open(dst, "w:gz") as tf:
        for rel, content in [
            ("profile/settings.json", settings),
            ("profile/cart-styles.json", cart_styles),
            ("profile/display-names.json", display_names),
            ("profile/scrapes.json", scrapes_bytes),
            *custom_entries,
        ]:
            info = tarfile.TarInfo(rel)
            info.size = len(content)
            info.mode = 0o644
            tf.addfile(info, io.BytesIO(content))
        for fname, fpath in sorted(custom_art_files.items()):
            data = fpath.read_bytes()
            info = tarfile.TarInfo(f"artwork/custom/{fname}")
            info.size = len(data)
            info.mode = 0o644
            tf.addfile(info, io.BytesIO(data))


def patch_boot_bytes(boot_raw: bytes, init_sh_bytes: bytes, *, input_profile: str | None = None) -> bytes:
    parsed = d2.parse_boot_v2(boot_raw)
    entries = d2.unpack_cpio_newc(
        zlib.decompress(parsed["ramdisk_gz"], 16 + zlib.MAX_WBITS)
    )
    new_entries = []
    found_init_sh = False
    for name, meta, data in entries:
        if name == "grow/h700-initial-setup.sh":
            data = init_sh_bytes
            found_init_sh = True
        elif name == "grow/grow-userdata.sh":
            data = NEW_GROW_SH
        new_entries.append((name, meta, data))
    assert found_init_sh, "Missing grow/h700-initial-setup.sh in boot ramdisk"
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
    return rebuilt + b"\x00" * (BOOT_SIZE - len(rebuilt))


def prepare_payload(*, lite_retroarch: bool = False, android_tab: bool = True) -> dict[str, Path]:
    payload_dir = WORK / "payload"
    payload_dir.mkdir(parents=True, exist_ok=True)
    for src in (RA_APK, COFFEE_APK, HOME_APK, MT_APK, FONT_TTF, DISPLAY_NAMES_JSON):
        assert src.exists(), f"Missing source asset: {src}"

    ra_local = payload_dir / "RetroArch_G_v1.22.2.apk"
    if lite_retroarch:
        from build_h700_retroarch_lite import build_lite

        ra_local = payload_dir / "RetroArch-G-H700-Lite.apk"
        build_lite(RA_APK, ra_local)
    elif not ra_local.exists() or ra_local.stat().st_size != RA_APK.stat().st_size:
        shutil.copy2(RA_APK, ra_local)
    home_local = payload_dir / "Home.apk"
    shutil.copy2(HOME_APK, home_local)

    files: dict[str, Path] = {
        "init_sh": payload_dir / "h700-initial-setup.sh",
        "free_swap_rc": payload_dir / "free-swap.rc",
        "kl": payload_dir / "Vendor_0001_Product_0001_Version_0100.kl",
        "ra_presets": payload_dir / "ra-presets.tar.gz",
        "freedeck_profile": payload_dir / "freedeck-profile.tar.gz",
        "freedeck_appdata": payload_dir / "freedeck-appdata.tar.gz",
        "ctx": payload_dir / "vendor_file.ctx",
        "ra_apk": ra_local,
        "coffee_apk": COFFEE_APK,
        "home_apk": home_local,
        "mt_apk": MT_APK,
        "font": FONT_TTF,
    }
    if lite_retroarch:
        files["ra_lite"] = payload_dir / "ra-share-lite.tar.gz"
    files["init_sh"].write_bytes(patch_gamma_apps_init_sh(patch_magisk_init_sh(with_initial_media_volume(H700_INITIAL_SETUP_SH))).encode("utf-8"))
    files["free_swap_rc"].write_bytes(FREE_SWAP_RC.encode("utf-8"))
    files["kl"].write_bytes(H700_KEYLAYOUT.encode("utf-8"))
    files["ctx"].write_bytes(b"u:object_r:vendor_file:s0\x00")
    files["media_ctx"] = payload_dir / "media_rw.ctx"
    files["media_ctx"].write_bytes(b"u:object_r:media_rw_data_file:s0\x00")
    files["nomedia"] = payload_dir / ".nomedia"
    files["nomedia"].write_bytes(b"")
    build_ra_presets_tar(files["ra_presets"])
    build_freedeck_appdata_tar(files["freedeck_appdata"])
    scrapes_bytes, _, _ = build_slim_scrapes_data()
    build_freedeck_profile_tar(files["freedeck_profile"], scrapes_bytes, android_tab=android_tab)
    return files


def prepare_userdata_payload(payload_dir: Path) -> tuple[list[tuple[Path, str]], Path]:
    """Build slimmed scrapes.json and collect (local_path, /media/0/... remote_path) pairs."""
    scrapes_bytes, needed_rel, key_count = build_slim_scrapes_data()
    items: list[tuple[Path, str]] = []

    for src_folder, (dst_folder, _plat) in ROM_DIR_MAP.items():
        folder_path = ROMS_SRC / src_folder
        assert folder_path.is_dir(), f"Missing ROM folder: {folder_path}"
        for rom_file in sorted(folder_path.iterdir()):
            if rom_file.is_file():
                items.append((rom_file, f"/media/0/ROMs/{dst_folder}/{rom_file.name}"))

    for rel in sorted(needed_rel):
        art_file = COVERS_SRC / "artwork" / rel
        if art_file.is_file():
            items.append((art_file, f"/media/0/Freedeck/artwork/{rel}"))

    scrapes_path = payload_dir / "scrapes.json"
    scrapes_path.write_bytes(scrapes_bytes)
    items.append((scrapes_path, "/media/0/Freedeck/profile/scrapes.json"))
    items.append((payload_dir / ".nomedia", "/media/0/Freedeck/artwork/.nomedia"))
    print(
        f"Prepared userdata payload: {len(items)} files "
        f"({len(needed_rel)} artwork, {key_count} scrape keys)"
    )
    return items, scrapes_path


def add_debugfs_file(
    cmds: list[str],
    reader,
    remote_dir: str,
    name: str,
    local_file: Path,
    ctx_file: Path,
    *,
    mode: str = "0100644",
    uid: int = 0,
    gid: int = 0,
    dir_exists: bool = True,
) -> None:
    exists = dir_exists and (find_ino(reader, f"{remote_dir}/{name}") is not None)
    cmds.append(f'cd "{remote_dir}"')
    if exists:
        cmds.append(f'rm "{name}"')
    cmds.extend([
        f'write "{to_cyg(local_file)}" "{name}"',
        f'sif "{name}" mode {mode}',
        f'sif "{name}" uid {uid}',
        f'sif "{name}" gid {gid}',
        f'ea_set -f "{to_cyg(ctx_file)}" "{name}" security.selinux',
    ])


def ensure_debugfs_dir(
    cmds: list[str],
    reader,
    path: str,
    ctx_file: Path,
    *,
    created: set[str] | None = None,
    mode: str = "040755",
    uid: int = 0,
    gid: int = 2000,
) -> bool:
    """Ensure directory chain exists; returns True if directory already existed on disk."""
    parts = [p for p in path.split("/") if p]
    cur = ""
    existed = True
    for part in parts:
        parent = cur or "/"
        cur = f"{cur}/{part}"
        if created is not None and cur in created:
            existed = False
            continue
        if find_ino(reader, cur) is None:
            existed = False
            cur_mode = "040770" if (uid == 1023 and cur == "/media") else mode
            cmds.extend([
                f'cd "{parent}"',
                f'mkdir "{part}"',
                f'sif "{part}" mode {cur_mode}',
                f'sif "{part}" uid {uid}',
                f'sif "{part}" gid {gid}',
                f'ea_set -f "{to_cyg(ctx_file)}" "{part}" security.selinux',
            ])
        if created is not None:
            created.add(cur)
    return existed


def patch_image(
    name: str,
    files: dict[str, Path],
    ud_items: list[tuple[Path, str]],
    *,
    force_vendor: bool = False,
    skip_userdata: bool = False,
    auto_shrink: bool = True,
    image_dir: Path = OUT_DIR,
) -> dict:
    from build_h700_share_image import copy_sparse_image, ext4_file_matches

    check_private_legacy_destination(image_dir, [name])
    release_img = image_dir / name
    assert release_img.exists(), f"Missing {release_img}"
    FREEDECK_STAGE_DIR.mkdir(parents=True, exist_ok=True)
    staged = release_img.resolve().parent != FREEDECK_STAGE_DIR.resolve()
    if staged:
        img = FREEDECK_STAGE_DIR / name
        print(f"Staging {release_img} -> {img} (sparse)...", flush=True)
        copy_sparse_image(release_img, img)
    else:
        img = release_img
    Ext4Reader = reader_class()

    no_heavy = is_no_stick_model(name.lower())
    init_text = files["init_sh"].read_bytes().decode("utf-8")
    input_files: dict[str, Path] = {}
    if no_heavy:
        ppsspp_block = (
            "install_single org.ppsspp.ppsspp /system/etc/ppsspp_1.18.1.apk\n"
            "merge_config org.ppsspp.ppsspp /system/etc/ppsspp.tar.xz\n"
        )
        assert ppsspp_block in init_text, "Missing PPSSPP install block in h700-initial-setup.sh"
        init_text = init_text.replace(ppsspp_block, "", 1)
        init_text = init_text.replace(" org.ppsspp.ppsspp", "")
        assert "install_single /" not in init_text and "merge_config /" not in init_text
    else:
        init_text = configure_ppsspp_first_boot(init_text)
        psp_input = WORK / f"{name}.{PSP_PRESET}"
        ppsspp_preset(img, psp_input)
        input_files[f"/preinstall/{PSP_PRESET}"] = psp_input
        input_files["/preinstall/ppsspp.apk"] = PPSSPP_OPENGL
    profile = profile_for(name)
    if ra_lite := files.get("ra_lite"):
        from build_h700_share_image import RA_SHARE_LITE, build_ra_share_lite_tar

        build_ra_share_lite_tar(img, ra_lite)
        input_files[f"/preinstall/{RA_SHARE_LITE}"] = ra_lite
        stock = "    merge_config com.retroarch.aarch64 /system/etc/retroarch.tar.xz"
        assert init_text.count(stock) == 1
        init_text = init_text.replace(stock, f'    merge_config com.retroarch.aarch64 "$PRE/{RA_SHARE_LITE}"', 1)
    if profile:
        driver_path = WORK / f"{name}.h700_stick_axes.ko"
        driver_path.write_bytes(native_input()[0])
        input_files[MODULE_PATH] = driver_path
    with img.open("rb") as f:
        userdata_size = next(p["size"] for p in check_gpt(f)["partitions"] if p["offset"] == UD_OFF)
        f.seek(BOOT_OFF)
        boot_raw = f.read(BOOT_SIZE)
        vr = Ext4Reader(f, VEN_OFF)
        base_vendor_ready = (
            not force_vendor
            and find_ino(vr, "/etc/init/free-swap.rc") is not None
            and find_ino(vr, "/etc/init/h700-power-opt.rc") is None
            and all(find_ino(vr, path) is not None for path in (
                "/preinstall/freedeck-tea-1.9.0.apk",
                "/bin/hw/android.hardware.bluetooth@1.0-service",
                "/etc/vintf/manifest/android.hardware.bluetooth@1.0-service.xml",
                "/preinstall/GammaNavigation.apk",
                "/priv-app/GammaReleaseLid/GammaReleaseLid.apk",
                "/preinstall/mt-manager.apk",
            ))
            and (tea_inode := find_ino(vr, "/preinstall/freedeck-tea-1.9.0.apk")) is not None
            and ext4_file_matches(f, VEN_OFF, vr, tea_inode, files["coffee_apk"])
            and (ra_inode := find_ino(vr, "/preinstall/RetroArch_G_v1.22.2.apk")) is not None
            and ext4_file_matches(f, VEN_OFF, vr, ra_inode, files["ra_apk"])
        )
        with_ps2 = (not no_heavy) and (find_ino(vr, "/preinstall/armsx2-nightly.apk") is not None)
    if with_ps2:
        from build_share_armsx2_apk import build_share_armsx2
        from integrate_h700_ps2_opt import build_armsx2_appdata_tar

        arms_apk = files["init_sh"].with_name("ARMSX2-self.apk")
        if "armsx2_input_apk" not in files:
            build_share_armsx2(arms_apk)
            files["armsx2_input_apk"] = arms_apk
        arms_preset = WORK / f"{name}.armsx2-appdata.tar.gz"
        build_armsx2_appdata_tar(arms_preset)
        input_files["/preinstall/armsx2-nightly.apk"] = arms_apk
        input_files["/preinstall/armsx2-appdata.tar.gz"] = arms_preset
        anchor = "merge_config com.dsemu.drastic /system/etc/drastic.tar.gz\n"
        assert init_text.count(anchor) == 1
        init_text = init_text.replace(anchor, anchor + '''
install_single com.armsx2.nightly "$PRE/armsx2-nightly.apk"
am force-stop com.armsx2.nightly || true
appops set com.armsx2.nightly MANAGE_EXTERNAL_STORAGE allow || true
merge_config com.armsx2.nightly "$PRE/armsx2-appdata.tar.gz"
''', 1)
    from h700_pinyin_firstboot import configure_pinyin
    init_sh_bytes = configure_pinyin(optimize_setup_swap(with_h700_emulators(init_text))).encode("utf-8")
    new_boot = patch_boot_bytes(boot_raw, init_sh_bytes, input_profile=profile)

    with img.open("rb") as f:
        vr = Ext4Reader(f, VEN_OFF)
        input_vendor_ready = all(
            (inode := find_ino(vr, path)) is not None and ext4_file_matches(f, VEN_OFF, vr, inode, src)
            for path, src in input_files.items()
        )
    if not base_vendor_ready or not input_vendor_ready:
        ven_work = WORK / f"{name}.vendor.ext4"
        dump_sparse_slice(img, VEN_OFF, VEN_SIZE, ven_work)
        with ven_work.open("rb") as f:
            reader = Ext4Reader(f, 0)
            cmds: list[str] = []
            ensure_debugfs_dir(cmds, reader, "/preinstall", files["ctx"])
            if not base_vendor_ready:
                ensure_debugfs_dir(cmds, reader, "/etc/init", files["ctx"])
                ensure_debugfs_dir(cmds, reader, "/usr/keylayout", files["ctx"])
                add_debugfs_file(cmds, reader, "/etc/init", "free-swap.rc", files["free_swap_rc"], files["ctx"])
                add_debugfs_file(cmds, reader, "/usr/keylayout", "Vendor_0001_Product_0001_Version_0100.kl",
                                 files["kl"], files["ctx"])
                for remote_name, key in (
                    ("RetroArch_G_v1.22.2.apk", "ra_apk"),
                    ("freedeck-tea-1.9.0.apk", "coffee_apk"),
                    ("Home.apk", "home_apk"),
                    ("mt-manager.apk", "mt_apk"),
                    ("MSYH.TTF", "font"),
                    ("ra-presets.tar.gz", "ra_presets"),
                    ("freedeck-profile.tar.gz", "freedeck_profile"),
                    ("freedeck-appdata.tar.gz", "freedeck_appdata"),
                ):
                    add_debugfs_file(cmds, reader, "/preinstall", remote_name, files[key], files["ctx"])
            for remote_path, src in input_files.items():
                directory, filename = remote_path.rsplit("/", 1)
                add_debugfs_file(cmds, reader, directory, filename, src, files["ctx"])
            cmds.append('cd "/preinstall"')
            for old_name in OLD_FREEDECK_PREINSTALL:
                if find_ino(reader, f"/preinstall/{old_name}") is not None:
                    cmds.append(f'rm "{old_name}"')
            if no_heavy:
                for old_name in HEAVY_EMU_PREINSTALL:
                    if find_ino(reader, f"/preinstall/{old_name}") is not None:
                        cmds.append(f'rm "{old_name}"')
            cmds.extend(build_bt_vendor_debugfs_cmds(reader, WORK / "bt_stage"))
            cmds.extend(build_gamma_apps_vendor_debugfs_cmds(reader, WORK / "gamma_apps_stage"))
            # 暂停息屏调频，排除其对待机唤醒的影响。
            for power_opt_file in ("/etc/init/h700-power-opt.rc", "/bin/h700-power-governor.sh"):
                if find_ino(reader, power_opt_file) is not None:
                    cmds.append(f'rm "{power_opt_file}"')

        dbg_script = WORK / f"{name}.vendor.debugfs"
        dbg_script.write_text("\n".join(cmds) + "\n", encoding="utf-8")
        run_tool([DEBUGFS, "-w", "-f", to_cyg(dbg_script), to_cyg(ven_work)])
        fix_res = subprocess.run([E2FSCK, "-f", "-y", to_cyg(ven_work)], capture_output=True, text=True)
        assert fix_res.returncode in (0, 1), f"e2fsck -f -y failed ({fix_res.returncode}): {fix_res.stdout}\n{fix_res.stderr}"
        run_tool([E2FSCK, "-f", "-n", to_cyg(ven_work)])
    else:
        ven_work = None
        dbg_script = None

    needs_heavy_ud_clean = False
    if no_heavy:
        with img.open("rb") as f:
            ur_chk = Ext4Reader(f, UD_OFF)
            needs_heavy_ud_clean = any(find_ino(ur_chk, d) is not None for d in HEAVY_EMU_USERDATA_DIRS)

    if not skip_userdata or needs_heavy_ud_clean:
        ud_work = WORK / f"{name}.userdata.ext4"
        dump_sparse_slice(img, UD_OFF, userdata_size, ud_work)
        with ud_work.open("rb") as f:
            ud_reader = Ext4Reader(f, 0)
            ud_cmds: list[str] = []
            if not skip_userdata:
                created_dirs: set[str] = set()
                for local_path, remote_path in ud_items:
                    remote_dir = remote_path.rsplit("/", 1)[0]
                    fname = remote_path.rsplit("/", 1)[1]
                    existed = ensure_debugfs_dir(
                        ud_cmds,
                        ud_reader,
                        remote_dir,
                        files["media_ctx"],
                        created=created_dirs,
                        mode="040775",
                        uid=1023,
                        gid=1023,
                    )
                    add_debugfs_file(
                        ud_cmds,
                        ud_reader,
                        remote_dir,
                        fname,
                        local_path,
                        files["media_ctx"],
                        mode="0100664",
                        uid=1023,
                        gid=1023,
                        dir_exists=existed,
                    )
            if no_heavy:
                for heavy_dir in HEAVY_EMU_USERDATA_DIRS:
                    _collect_rm_dir_cmds(ud_reader, heavy_dir, ud_cmds)

        ud_dbg = WORK / f"{name}.userdata.debugfs"
        ud_dbg.write_text("\n".join(ud_cmds) + "\n", encoding="utf-8")
        run_tool([DEBUGFS, "-w", "-f", to_cyg(ud_dbg), to_cyg(ud_work)])
        run_tool([E2FSCK, "-f", "-n", to_cyg(ud_work)])
    else:
        ud_work = None
        ud_dbg = None

    with img.open("r+b") as f:
        f.seek(BOOT_OFF)
        f.write(new_boot)
        if ven_work is not None:
            with ven_work.open("rb") as vf:
                f.seek(VEN_OFF)
                rem = VEN_SIZE
                while rem:
                    d = vf.read(min(CHUNK, rem))
                    f.write(d)
                    rem -= len(d)
        if ud_work is not None:
            with ud_work.open("rb") as uf:
                f.seek(UD_OFF)
                rem = userdata_size
                while rem:
                    d = uf.read(min(CHUNK, rem))
                    f.write(d)
                    rem -= len(d)
        f.flush()

    if ven_work is not None and ven_work.exists():
        ven_work.unlink()
    if dbg_script is not None and dbg_script.exists():
        dbg_script.unlink()
    if ud_work is not None and ud_work.exists():
        ud_work.unlink()
    if ud_dbg is not None and ud_dbg.exists():
        ud_dbg.unlink()

    h = hashlib.sha256()
    with img.open("rb") as f:
        vr = Ext4Reader(f, VEN_OFF)
        for check_path in (
            "/etc/init/free-swap.rc",
            "/usr/keylayout/Vendor_0001_Product_0001_Version_0100.kl",
            "/preinstall/RetroArch_G_v1.22.2.apk",
            "/preinstall/freedeck-tea-1.9.0.apk",
            "/preinstall/Home.apk",
            "/preinstall/MSYH.TTF",
            "/preinstall/ra-presets.tar.gz",
            "/preinstall/freedeck-profile.tar.gz",
        ):
            assert find_ino(vr, check_path) is not None, f"{name}: missing vendor {check_path}"
        for remote_path, src in input_files.items():
            inode = find_ino(vr, remote_path)
            assert inode and ext4_file_matches(f, VEN_OFF, vr, inode, src), remote_path

        ur = Ext4Reader(f, UD_OFF)
        for check_path in (
            "/media/0/Freedeck/profile/scrapes.json",
            "/media/0/Freedeck/artwork/.nomedia",
            "/media/0/ROMs/nes",
            "/media/0/ROMs/snes",
            "/media/0/ROMs/fbneo",
            "/media/0/ROMs/psx",
        ):
            assert find_ino(ur, check_path) is not None, f"{name}: missing userdata {check_path}"

        f.seek(BOOT_OFF)
        chk_boot = d2.parse_boot_v2(f.read(BOOT_SIZE))
        chk_entries = {
            n: d
            for n, _, d in d2.unpack_cpio_newc(
                zlib.decompress(chk_boot["ramdisk_gz"], 16 + zlib.MAX_WBITS)
            )
        }
        assert chk_entries["grow/h700-initial-setup.sh"] == init_sh_bytes

    if auto_shrink:
        shrunk, old_sz, new_sz = shrink_userdata_image(img, WORK)
        if shrunk:
            print(f"SHRINK {name}: {old_sz / (1024**3):.2f} GiB -> {new_sz / (1024**3):.2f} GiB", flush=True)

    with img.open("rb") as f:
        f.seek(0)
        while True:
            d = f.read(CHUNK)
            if not d:
                break
            h.update(d)

    sha = h.hexdigest()
    (FREEDECK_STAGE_DIR / f"{name}.sha256").write_text(f"{sha} *{name}\n", encoding="utf-8")
    if staged:
        pending = release_img.with_name(name + ".pending")
        copy_sparse_image(img, pending)
        with pending.open("rb") as f:
            assert hashlib.file_digest(f, "sha256").hexdigest() == sha, pending
        os.replace(pending, release_img)
        img.unlink(missing_ok=True)
    return {"image": name, "size": release_img.stat().st_size, "sha256": sha}


def main() -> None:
    parser = argparse.ArgumentParser(description="Integrate FreeDeck Coffee + RA G + ROMs/covers + optimizations into H700 images.")
    parser.add_argument("--images", nargs="*", default=ALL_IMAGES, help="要处理的 H700 镜像文件名")
    parser.add_argument("--force-vendor", action="store_true", help="Rewrite vendor partition even if preinstall already exists")
    parser.add_argument("--skip-userdata", action="store_true", help="Skip rewriting userdata ROMs/artwork")
    parser.add_argument("--image-dir", type=Path, help="自用镜像目录或分享模式的底座目录")
    parser.add_argument(
        "--lite-retroarch",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="预装 H700 轻量 RetroArch APK（默认开启）",
    )
    parser.add_argument(
        "--android-tab",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="是否在 FreeDeck 中默认开启安卓应用分页及预置应用（自用版默认开启）",
    )
    parser.add_argument(
        "--auto-shrink",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="是否在生成镜像后自动收缩 userdata 分区并截断尾部空白（默认开启）",
    )
    parser.add_argument("--mode", choices=["self", "share"], default="self", help="self 为 FreeDeck 自用版，share 为 ES-DE 分享版")
    args = parser.parse_args()

    if args.mode == "share":
        from build_h700_share_image import main as share_main

        share_args = ["--images", *args.images]
        if args.image_dir:
            share_args += ["--source-dir", str(args.image_dir)]
        if args.lite_retroarch:
            share_args.append("--lite-retroarch")
        if not args.auto_shrink:
            share_args.append("--no-auto-shrink")
        share_main(share_args)
        return

    try:
        check_private_legacy_destination(args.image_dir or OUT_DIR, args.images)
    except ValueError as error:
        parser.error(str(error))
    files = prepare_payload(lite_retroarch=args.lite_retroarch, android_tab=args.android_tab)
    ud_items = [] if args.skip_userdata else prepare_userdata_payload(WORK / "payload")[0]
    t0 = time.time()
    results = []
    for name in args.images:
        t1 = time.time()
        res = patch_image(
            name,
            files,
            ud_items,
            force_vendor=args.force_vendor,
            skip_userdata=args.skip_userdata,
            auto_shrink=args.auto_shrink,
            image_dir=args.image_dir or OUT_DIR,
        )
        results.append(res)
        print(f"OK {name}: sha256={res['sha256']} ({time.time() - t1:.1f}s)", flush=True)

    manifest = ROOT / "H700-FREEDECK-COFFEE-20261122.manifest.json"
    manifest.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"ALL DONE in {time.time() - t0:.1f}s -> {manifest}", flush=True)


if __name__ == "__main__":
    main()
