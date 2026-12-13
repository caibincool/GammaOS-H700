"""Shared Magisk v31.1 boot ramdisk & setup script integration for H700 GammaOS images."""
from __future__ import annotations

import zipfile
from pathlib import Path

from h700_paths import RESOURCES_DIR

DEFAULT_MAGISK_APK = RESOURCES_DIR / "magisk" / "Magisk-v31.1.apk"

H700_MAGISK_RC = """# Magisk daemon & boot stages for RG28XX/H700
on post-fs-data
    start logd
    mount tmpfs tmpfs /debug_ramdisk mode=0755
    mkdir /debug_ramdisk/.magisk 0711 root root
    mkdir /debug_ramdisk/.magisk/mirror 0700 root root
    mkdir /debug_ramdisk/.magisk/block 0700 root root
    mkdir /debug_ramdisk/.magisk/worker 0700 root root
    mkdir /debug_ramdisk/.magisk/pts 0700 root root
    mkdir /debug_ramdisk/.magisk/device 0711 root root
    write /debug_ramdisk/.magisk/config "KEEPVERITY=false\\nKEEPFORCEENCRYPT=false\\nRECOVERYMODE=false\\nVENDORBOOT=false\\n"
    chmod 0600 /debug_ramdisk/.magisk/config
    copy /data/adb/magisk/magisk /debug_ramdisk/magisk
    chmod 0755 /debug_ramdisk/magisk
    copy /data/adb/magisk/magisk32 /debug_ramdisk/magisk32
    chmod 0755 /debug_ramdisk/magisk32
    copy /data/adb/magisk/magiskpolicy /debug_ramdisk/magiskpolicy
    chmod 0755 /debug_ramdisk/magiskpolicy
    symlink magisk /debug_ramdisk/su
    symlink magisk /debug_ramdisk/resetprop
    symlink magiskpolicy /debug_ramdisk/supolicy
    symlink /dev/block/mmcblk0p7 /debug_ramdisk/.magisk/block/preinit
    exec u:r:magisk:s0 0 0 -- /debug_ramdisk/magisk --post-fs-data

on property:vold.decrypt=trigger_restart_framework
    exec u:r:magisk:s0 0 0 -- /debug_ramdisk/magisk --service

on nonencrypted
    exec u:r:magisk:s0 0 0 -- /debug_ramdisk/magisk --service

on property:sys.boot_completed=1
    exec u:r:magisk:s0 0 0 -- /debug_ramdisk/magisk --boot-complete
"""

INIT_ANCHOR = "echo '[gamma-handoff] TV keyboard DPAD_CENTER; resumable offline setup enabled' >> \"$LOG\""

INIT_MAGISK_BLOCK = """echo '[gamma-handoff] TV keyboard DPAD_CENTER; resumable offline setup enabled' >> "$LOG"

# Magisk runtime & SELinux handoff (preserves /android-root/data mount)
if [ -x /magisk/magisk64 ]; then
    cp /magisk/magisk64 /android-root/debug_ramdisk/magisk &&
        chmod 0755 /android-root/debug_ramdisk/magisk
    cp /magisk/magisk32 /android-root/debug_ramdisk/magisk32 &&
        chmod 0755 /android-root/debug_ramdisk/magisk32
    cp /magisk/magiskpolicy /android-root/debug_ramdisk/magiskpolicy &&
        chmod 0755 /android-root/debug_ramdisk/magiskpolicy
    ln -sf magisk /android-root/debug_ramdisk/su
    ln -sf magisk /android-root/debug_ramdisk/resetprop
    ln -sf magiskpolicy /android-root/debug_ramdisk/supolicy

    mkdir -p /android-root/debug_ramdisk/.magisk/mirror \\
        /android-root/debug_ramdisk/.magisk/block \\
        /android-root/debug_ramdisk/.magisk/worker \\
        /android-root/debug_ramdisk/.magisk/pts \\
        /android-root/debug_ramdisk/.magisk/device
    chmod 0711 /android-root/debug_ramdisk/.magisk /android-root/debug_ramdisk/.magisk/device
    ln -sf /dev/block/mmcblk0p7 /android-root/debug_ramdisk/.magisk/block/preinit
    printf '%s\\n' 'KEEPVERITY=false' 'KEEPFORCEENCRYPT=false' 'RECOVERYMODE=false' 'VENDORBOOT=false' \\
        > /android-root/debug_ramdisk/.magisk/config
    chmod 0600 /android-root/debug_ramdisk/.magisk/config

    mkdir -p /android-root/data/adb/magisk \\
        /android-root/data/adb/modules \\
        /android-root/data/adb/post-fs-data.d \\
        /android-root/data/adb/service.d
    chmod 0700 /android-root/data/adb
    chmod 0755 /android-root/data/adb/magisk \\
        /android-root/data/adb/modules \\
        /android-root/data/adb/post-fs-data.d \\
        /android-root/data/adb/service.d
    if [ ! -x /android-root/data/adb/magisk/busybox ] || [ ! -x /android-root/data/adb/magisk/magisk ] || [ ! -x /android-root/data/adb/magisk/magisk64 ] || [ ! -x /android-root/data/adb/magisk/magiskinit ] || ! grep -qxF 'MAGISK_VER_CODE=31100' /android-root/data/adb/magisk/util_functions.sh 2>/dev/null; then
        cp /magisk/busybox /android-root/data/adb/magisk/busybox
        cp /magisk/magisk64 /android-root/data/adb/magisk/magisk
        cp /magisk/magisk64 /android-root/data/adb/magisk/magisk64
        cp /magisk/magisk32 /android-root/data/adb/magisk/magisk32
        cp /magisk/magiskpolicy /android-root/data/adb/magisk/magiskpolicy
        cp /magisk/magiskboot /android-root/data/adb/magisk/magiskboot
        cp /magisk/magiskinit /android-root/data/adb/magisk/magiskinit
        cp /magisk/bootctl /android-root/data/adb/magisk/bootctl
        cp /magisk/init-ld /android-root/data/adb/magisk/init-ld
        cp /magisk/boot_patch.sh /android-root/data/adb/magisk/boot_patch.sh
        cp /magisk/addon.d.sh /android-root/data/adb/magisk/addon.d.sh
        cp /magisk/util_functions.sh /android-root/data/adb/magisk/util_functions.sh
        chmod 0755 /android-root/data/adb/magisk/busybox \\
            /android-root/data/adb/magisk/magisk \\
            /android-root/data/adb/magisk/magisk64 \\
            /android-root/data/adb/magisk/magisk32 \\
            /android-root/data/adb/magisk/magiskpolicy \\
            /android-root/data/adb/magisk/magiskboot \\
            /android-root/data/adb/magisk/magiskinit \\
            /android-root/data/adb/magisk/bootctl \\
            /android-root/data/adb/magisk/init-ld \\
            /android-root/data/adb/magisk/boot_patch.sh \\
            /android-root/data/adb/magisk/addon.d.sh
        chmod 0644 /android-root/data/adb/magisk/util_functions.sh
    fi

    cp /magisk/h700-magisk.rc /android-root/metadata/gamma-init/h700-magisk.rc &&
        chmod 0644 /android-root/metadata/gamma-init/h700-magisk.rc
    cp /magisk/Magisk-v31.1.apk /android-root/metadata/Magisk-v31.1.apk &&
        chmod 0644 /android-root/metadata/Magisk-v31.1.apk
    if [ -f /android-root/init.environ.rc ] && ! grep -q '/debug_ramdisk' /android-root/init.environ.rc; then
        sed 's|export PATH |export PATH /debug_ramdisk:|' /android-root/init.environ.rc > /android-root/metadata/gamma-init-environ.rc &&
            chmod 0750 /android-root/metadata/gamma-init-environ.rc &&
            mount -o bind /android-root/metadata/gamma-init-environ.rc /android-root/init.environ.rc || true
    fi

    if [ -x /android-root/system/bin/bootstrap/linker64 ] && [ -d /android-root/system/lib64/bootstrap ]; then
        mount -o remount,exec /android-root/apex 2>/dev/null || true
        mkdir -p /android-root/apex/com.android.runtime/bin /android-root/apex/com.android.runtime/lib64/bionic
        cp /android-root/system/bin/bootstrap/linker64 /android-root/apex/com.android.runtime/bin/linker64
        cp /android-root/system/lib64/bootstrap/*.so /android-root/apex/com.android.runtime/lib64/bionic/
        chmod 0755 /android-root/apex/com.android.runtime/bin/linker64 /android-root/apex/com.android.runtime/lib64/bionic/*.so
    fi

    if chroot /android-root /debug_ramdisk/magiskpolicy \\
        --compile-split --save /metadata/precompiled_sepolicy --magisk \\
        "allow magisk tmpfs file { entrypoint execute read open getattr map }" >> "$LOG" 2>&1 || \\
       chroot /android-root /debug_ramdisk/magiskpolicy \\
        --load /vendor/etc/selinux/precompiled_sepolicy \\
        --save /metadata/precompiled_sepolicy --magisk \\
        "allow magisk tmpfs file { entrypoint execute read open getattr map }" >> "$LOG" 2>&1; then
        mkdir -p /android-root/metadata/gamma-vendor-selinux
        cp -a /android-root/vendor/etc/selinux/. /android-root/metadata/gamma-vendor-selinux/
        cp /android-root/metadata/precompiled_sepolicy /android-root/metadata/gamma-vendor-selinux/precompiled_sepolicy
        chmod 0644 /android-root/metadata/gamma-vendor-selinux/precompiled_sepolicy
        [ -f /android-root/system/etc/selinux/plat_sepolicy_and_mapping.sha256 ] && \\
            cp /android-root/system/etc/selinux/plat_sepolicy_and_mapping.sha256 \\
               /android-root/metadata/gamma-vendor-selinux/precompiled_sepolicy.plat_sepolicy_and_mapping.sha256
        [ -f /android-root/system/product/etc/selinux/product_sepolicy_and_mapping.sha256 ] && \\
            cp /android-root/system/product/etc/selinux/product_sepolicy_and_mapping.sha256 \\
               /android-root/metadata/gamma-vendor-selinux/precompiled_sepolicy.product_sepolicy_and_mapping.sha256
        [ -f /android-root/system/system_ext/etc/selinux/system_ext_sepolicy_and_mapping.sha256 ] && \\
            cp /android-root/system/system_ext/etc/selinux/system_ext_sepolicy_and_mapping.sha256 \\
               /android-root/metadata/gamma-vendor-selinux/precompiled_sepolicy.system_ext_sepolicy_and_mapping.sha256
        mount -o bind /android-root/metadata/gamma-vendor-selinux \\
            /android-root/vendor/etc/selinux ||
            echo '[h700-magisk] warning: unable to bind patched vendor selinux' >> "$LOG"
        echo '[h700-magisk] precompiled_sepolicy compiled & patched with Magisk rules' >> "$LOG"
    else
        echo '[h700-magisk] warning: magiskpolicy failed; continuing permissive' >> "$LOG"
    fi
    rm -rf /android-root/apex/com.android.runtime
    mount -o remount,noexec /android-root/apex 2>/dev/null || true
    echo '[h700-magisk] Magisk v31.1 staged in /debug_ramdisk' >> "$LOG"
fi"""


def patch_magisk_init_sh(txt: str) -> str:
    """Idempotently add com.topjohnwu.magisk install and verification to h700-initial-setup.sh."""
    if "com.topjohnwu.magisk" not in txt:
        for line in txt.splitlines():
            if "bellavita.toast" in line and "com.google.android.inputmethod.latin" in line:
                txt = txt.replace(
                    line,
                    line.replace("bellavita.toast ", "bellavita.toast com.topjohnwu.magisk ", 1),
                    1,
                )
                break
        toast_install = "install_single bellavita.toast /system/etc/Toast.apk"
        assert toast_install in txt, "Missing bellavita.toast install_single anchor"
        magisk_install = (
            "if ! dumpsys package com.topjohnwu.magisk 2>/dev/null | grep -q 'versionCode=31100'; then\n"
            "    status \"正在安装 com.topjohnwu.magisk\"\n"
            "    pm install -r -d --user 0 /metadata/Magisk-v31.1.apk || fail \"APK install failed: com.topjohnwu.magisk\"\n"
            "    installed com.topjohnwu.magisk || fail \"APK not registered: com.topjohnwu.magisk\"\n"
            "fi"
        )
        txt = txt.replace(
            toast_install,
            toast_install + "\n" + magisk_install,
            1,
        )
    return txt


def apply_magisk_ramdisk(
    entries: list[tuple[str, tuple[int, ...], bytes]],
    *,
    apk_path: Path = DEFAULT_MAGISK_APK,
) -> list[tuple[str, tuple[int, ...], bytes]]:
    """Inject Magisk v31.1 runtime, SELinux policy hook, and APK into d2 CPIO entries."""
    assert apk_path.is_file(), f"Missing Magisk APK: {apk_path}"

    max_ino = max((meta[0] for _, meta, _ in entries), default=1)
    out: list[tuple[str, tuple[int, ...], bytes]] = []
    patched_init = False

    for name, meta, data in entries:
        if name == "magisk" or name.startswith("magisk/"):
            continue
        if name == "init":
            txt = data.decode("utf-8")
            marker = "# Magisk runtime & SELinux handoff"
            if marker in txt:
                start_idx = txt.index(INIT_ANCHOR)
                end_tag = "echo '[h700-magisk] Magisk v31.1 staged in /debug_ramdisk' >> \"$LOG\"\nfi"
                end_idx = txt.index(end_tag, start_idx) + len(end_tag)
                txt = txt[:start_idx] + INIT_MAGISK_BLOCK + txt[end_idx:]
            else:
                assert INIT_ANCHOR in txt, "Missing Magisk init anchor in ramdisk /init"
                txt = txt.replace(INIT_ANCHOR, INIT_MAGISK_BLOCK, 1)
            data = txt.encode("utf-8")
            patched_init = True
        elif name == "grow/h700-initial-setup.sh":
            data = patch_magisk_init_sh(data.decode("utf-8")).encode("utf-8")
        out.append((name, meta, data))

    assert patched_init, "Missing /init in ramdisk"

    def make_meta(mode: int, size: int, nlink: int = 1) -> tuple[int, ...]:
        nonlocal max_ino
        max_ino += 1
        return (max_ino, mode, 0, 0, nlink, 0, size, 0, 0, 0, 0, 0, 0)

    out.append(("magisk", make_meta(0o040755, 0, nlink=2), b""))
    with zipfile.ZipFile(apk_path, "r") as z:
        payloads = [
            ("magisk/magisk64", 0o100755, z.read("lib/arm64-v8a/libmagisk.so")),
            ("magisk/magisk32", 0o100755, z.read("lib/armeabi-v7a/libmagisk.so")),
            ("magisk/magiskpolicy", 0o100755, z.read("lib/arm64-v8a/libmagiskpolicy.so")),
            ("magisk/busybox", 0o100755, z.read("lib/arm64-v8a/libbusybox.so")),
            ("magisk/magiskboot", 0o100755, z.read("lib/arm64-v8a/libmagiskboot.so")),
            ("magisk/magiskinit", 0o100755, z.read("lib/arm64-v8a/libmagiskinit.so")),
            ("magisk/bootctl", 0o100755, z.read("lib/arm64-v8a/libbootctl.so")),
            ("magisk/init-ld", 0o100755, z.read("lib/arm64-v8a/libinit-ld.so")),
            ("magisk/boot_patch.sh", 0o100755, z.read("assets/boot_patch.sh")),
            ("magisk/addon.d.sh", 0o100755, z.read("assets/addon.d.sh")),
            ("magisk/util_functions.sh", 0o100644, z.read("assets/util_functions.sh")),
        ]
    payloads.append(("magisk/h700-magisk.rc", 0o100644, H700_MAGISK_RC.encode("utf-8")))
    payloads.append(("magisk/Magisk-v31.1.apk", 0o100644, apk_path.read_bytes()))

    for name, mode, data in payloads:
        out.append((name, make_meta(mode, len(data)), data))
    return out
