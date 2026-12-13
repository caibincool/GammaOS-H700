"""将 ARMSX2 (nightly-20261122) + H700 专属 OpenGL ES 3.2 / 四核 A53 / 1GB 内存与系统调度优化整合进现有 7 个 H700 GammaOS 镜像并打包 .zip。"""
from __future__ import annotations

import concurrent.futures
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
import xml.sax.saxutils as xml_esc
import zipfile
import zlib
from pathlib import Path

from build_h700_repaired_images import reader_class
from fix_h700_boot_and_su_stub import (
    BOOT_OFF,
    BOOT_SIZE,
    CHUNK,
    DEBUGFS,
    E2FSCK,
    dump_sparse_slice,
    find_ino,
    run_tool,
    to_cyg,
)
from integrate_freedeck_h700 import (
    FREE_SWAP_RC,
    H700_INITIAL_SETUP_SH,
    VEN_OFF,
    VEN_SIZE,
    add_debugfs_file,
    ensure_debugfs_dir,
    patch_boot_bytes,
)

from h700_paths import OUTPUT_DIR as OUT_DIR
from h700_paths import RESOURCES_DIR, WORK_DIR
from lib import boot_tools as d2

WORK = WORK_DIR / "h700-ps2-opt"
ARMSX2_APK = RESOURCES_DIR / "emulators" / "ARMSX2.apk"

IMAGES = [
    "GammaOS-H700-rg35xxh.img",
]

FREE_SWAP_PS2_RC = FREE_SWAP_RC + """    write /proc/sys/vm/page-cluster 0
    write /proc/sys/vm/min_free_kbytes 16384
    setprop debug.hwui.renderer skiagl
    exec - root root -- /vendor/bin/sh /vendor/bin/h700-ps2-tune.sh
"""

H700_PS2_TUNE_SH = """#!/vendor/bin/sh
# H700 PS2 (Cortex-A53 x4 + Mali-G31 MP2 + 1GB RAM) system & GPU tuning
for GOV in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do
    [ -w "$GOV" ] && echo performance > "$GOV" 2>/dev/null || true
done
for DEV in /sys/class/misc/mali0/device/devfreq/* /sys/class/devfreq/*gpu* /sys/class/devfreq/*mali*; do
    if [ -w "$DEV/governor" ]; then
        echo performance > "$DEV/governor" 2>/dev/null || true
    fi
done
echo 0 > /proc/sys/vm/page-cluster 2>/dev/null || true
echo 16384 > /proc/sys/vm/min_free_kbytes 2>/dev/null || true
"""


def build_h700_initial_setup_sh() -> bytes:
    """Extend H700_INITIAL_SETUP_SH with ARMSX2 Nightly install, OpenGL ES preset merge, and /ROMs/ps2 folder."""
    txt = H700_INITIAL_SETUP_SH

    old_verify = (
        "        com.dsemu.drastic com.retroarch.aarch64 com.gammaos.displayloading \\\n"
        "        bellavita.toast com.google.android.inputmethod.latin; do"
    )
    new_verify = (
        "        com.dsemu.drastic com.retroarch.aarch64 com.armsx2.nightly com.gammaos.displayloading \\\n"
        "        bellavita.toast com.google.android.inputmethod.latin; do"
    )
    assert old_verify in txt, "verify_packages marker not found"
    txt = txt.replace(old_verify, new_verify, 1)

    old_emulators = (
        "install_single com.dsemu.drastic /system/etc/drastic_r2.6.0.4a.apk\n"
        "merge_config com.dsemu.drastic /system/etc/drastic.tar.gz\n"
    )
    new_emulators = old_emulators + (
        "\ninstall_single com.armsx2.nightly \"$PRE/armsx2-nightly.apk\"\n"
        "am force-stop com.armsx2.nightly || true\n"
        "appops set com.armsx2.nightly MANAGE_EXTERNAL_STORAGE allow || true\n"
        "pm grant com.armsx2.nightly android.permission.READ_EXTERNAL_STORAGE || true\n"
        "pm grant com.armsx2.nightly android.permission.WRITE_EXTERNAL_STORAGE || true\n"
        "merge_config com.armsx2.nightly \"$PRE/armsx2-appdata.tar.gz\"\n"
        "mkdir -p /data/media/0/ROMs/ps2\n"
        "chown 1023:1023 /data/media/0/ROMs/ps2 || true\n"
    )
    assert old_emulators in txt, "emulators marker not found"
    txt = txt.replace(old_emulators, new_emulators, 1)

    old_perms = "for PKG in org.ppsspp.ppsspp com.retroarch.aarch64; do"
    new_perms = "for PKG in org.ppsspp.ppsspp com.retroarch.aarch64 com.armsx2.nightly; do"
    assert old_perms in txt, "perms marker not found"
    txt = txt.replace(old_perms, new_perms, 1)

    from bundled_emulators import with_h700_emulators
    return with_h700_emulators(txt).encode("utf-8")


def build_armsx2_appdata_tar(dst: Path) -> None:
    """Create armsx2-appdata.tar.gz with H700 OpenGL ES + 4x A53 + 1GB RAM optimized global config."""
    global_cfg = {
        "fpsLimit": 0,
        "frameSkip": 0,
        "skipDuplicateFrames": False,
        "enableFastBoot": True,
        "frameLimitEnable": True,
        "nominalSpeedPercent": 100,
        "renderer": "opengl",
        "upscaleFloat": 1.0,
        "customDriverId": "",
        "eeCycleRate": -1,
        "eeCycleSkip": 1,
        "dynamicEeCycleRate": False,
        "mtvu": False,
        "iopThread": True,
        "vu1Instant": True,
        "vuFlagHack": True,
        "fastCDVD": True,
        "waitLoop": True,
        "intcStat": True,
        "recEE": True,
        "recIOP": True,
        "recVU0": True,
        "recVU1": True,
        "enableFastmem": True,
        "hwRov": False,
        "accurateBlendingUnit": 0,
        "gpuPaletteConversion": False,
        "hwMipmap": False,
        "texturePreloading": 1,
        "hardwareDownloadMode": 3,
        "vsyncQueueSize": 2,
        "affinityMode": 7,
        "audioTimeStretch": False,
        "spu2LightweightMix": True,
        "audioBufferMs": 60,
        "osdShowFps": False,
        "osdShowVps": False,
        "osdShowSpeed": False,
        "osdShowCpu": False,
        "osdShowGpu": False,
        "osdShowResolution": False,
        "osdShowGsStats": False,
        "osdShowFrameTimes": False,
        "osdShowHardwareInfo": False,
        "osdShowVersion": False,
    }
    cfg_json = json.dumps(global_cfg, separators=(",", ":"))
    prefs_xml = (
        "<?xml version='1.0' encoding='utf-8' standalone='yes' ?>\n"
        "<map>\n"
        '    <boolean name="setupComplete" value="true" />\n'
        '    <int name="pad.menu.keycode" value="110" />\n'
        '    <int name="pad.menu.keycode.mod" value="0" />\n'
        '    <int name="touch.visibilityMode" value="0" />\n'
        '    <float name="touch.opacity" value="0.0" />\n'
        '    <boolean name="touch.showPauseButton" value="false" />\n'
        '    <boolean name="touch.pauseTapToReveal" value="true" />\n'
        '    <string name="pad.lstick.mode">analog</string>\n'
        '    <string name="pad.rstick.mode">analog</string>\n'
        '    <int name="pad.map.circle" value="96" />\n'
        '    <int name="pad.map.cross" value="97" />\n'
        '    <int name="pad.map.triangle" value="100" />\n'
        '    <int name="pad.map.square" value="99" />\n'
        '    <string name="romsDirs">[&quot;/storage/emulated/0/ROMs/ps2&quot;]</string>\n'
        '    <string name="bios">/data/user/0/com.armsx2.nightly/files/bios/40D6C676.bin</string>\n'
        '    <string name="biosDir">/data/user/0/com.armsx2.nightly/files/bios</string>\n'
        f'    <string name="config.global">{xml_esc.escape(cfg_json)}</string>\n'
        '    <boolean name="config.migrated.rendererUpscale" value="true" />\n'
        '    <boolean name="config.migrated.orientationDriver" value="true" />\n'
        '    <boolean name="config.migrated.outputScale" value="true" />\n'
        '    <boolean name="config.migrated.osdDefaultOff" value="true" />\n'
        '    <boolean name="config.migrated.osdScale65" value="true" />\n'
        '    <boolean name="config.migrated.lowLatencyOff" value="true" />\n'
        '    <boolean name="config.migrated.affinityPerfCores" value="true" />\n'
        '    <boolean name="config.migrated.blendBasic" value="true" />\n'
        '    <boolean name="config.migrated.iopThreadNarrowTier" value="true" />\n'
        '    <boolean name="config.migrated.achievementsToSettings" value="true" />\n'
        "</map>\n"
    ).encode("utf-8")

    bios_tar = RESOURCES_DIR / "ps2" / "ps2-bios.tar.gz"
    with tarfile.open(dst, "w:gz") as tf:
        for rel, content in (
            ("data/data/com.armsx2.nightly/shared_prefs/ARMSX2.xml", prefs_xml),
            ("sdcard/ARMSX2/armsx2-settings.json", cfg_json.encode("utf-8")),
        ):
            info = tarfile.TarInfo(rel)
            info.size = len(content)
            info.mode = 0o600 if rel.startswith("data/") else 0o644
            tf.addfile(info, io.BytesIO(content))
        if bios_tar.exists():
            with tarfile.open(bios_tar, "r:gz") as btf:
                for m in btf.getmembers():
                    if m.isfile() and m.name.startswith("./files/bios/"):
                        bdata = btf.extractfile(m).read()
                        rel = "data/data/com.armsx2.nightly/files/bios/" + Path(m.name).name
                        info = tarfile.TarInfo(rel)
                        info.size = len(bdata)
                        info.mode = 0o644
                        tf.addfile(info, io.BytesIO(bdata))


def run_allow(cmd: list[str], allow: tuple[int, ...] = (0,)) -> None:
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode not in allow:
        raise RuntimeError(f"Command failed ({res.returncode}): {' '.join(cmd)}\n{res.stdout}\n{res.stderr}")


def prepare_payload() -> dict[str, Path]:
    WORK.mkdir(parents=True, exist_ok=True)
    assert ARMSX2_APK.exists(), f"Missing {ARMSX2_APK}"
    pdir = WORK / "payload"
    pdir.mkdir(parents=True, exist_ok=True)

    files = {
        "init_sh": pdir / "h700-initial-setup.sh",
        "free_swap_rc": pdir / "free-swap.rc",
        "ps2_tune_sh": pdir / "h700-ps2-tune.sh",
        "armsx2_apk": pdir / "armsx2-nightly.apk",
        "armsx2_appdata": pdir / "armsx2-appdata.tar.gz",
        "ctx": pdir / "vendor_file.ctx",
    }
    files["init_sh"].write_bytes(build_h700_initial_setup_sh())
    files["free_swap_rc"].write_bytes(FREE_SWAP_PS2_RC.encode("utf-8"))
    files["ps2_tune_sh"].write_bytes(H700_PS2_TUNE_SH.encode("utf-8"))
    shutil.copy2(ARMSX2_APK, files["armsx2_apk"])
    build_armsx2_appdata_tar(files["armsx2_appdata"])
    files["ctx"].write_bytes(b"u:object_r:vendor_file:s0\x00")
    return files


def patch_one_image(name: str, files: dict[str, Path]) -> dict:
    t0 = time.time()
    img = OUT_DIR / name
    assert img.exists(), f"Missing {img}"
    print(f"==> Patching {name} ...", flush=True)

    init_sh_bytes = files["init_sh"].read_bytes()
    with img.open("rb") as f:
        f.seek(BOOT_OFF)
        boot_raw = f.read(BOOT_SIZE)
    new_boot = patch_boot_bytes(boot_raw, init_sh_bytes)

    ven_work = WORK / f"{name}.vendor.ext4"
    dump_sparse_slice(img, VEN_OFF, VEN_SIZE, ven_work)
    Ext4Reader = reader_class()
    with ven_work.open("rb") as f:
        vr = Ext4Reader(f, 0)
        cmds: list[str] = []
        ensure_debugfs_dir(cmds, vr, "/etc/init", files["ctx"])
        ensure_debugfs_dir(cmds, vr, "/bin", files["ctx"])
        ensure_debugfs_dir(cmds, vr, "/preinstall", files["ctx"])
        add_debugfs_file(cmds, vr, "/etc/init", "free-swap.rc", files["free_swap_rc"], files["ctx"])
        add_debugfs_file(cmds, vr, "/bin", "h700-ps2-tune.sh", files["ps2_tune_sh"], files["ctx"], mode="0100755", uid=0, gid=2000)
        add_debugfs_file(cmds, vr, "/preinstall", "armsx2-nightly.apk", files["armsx2_apk"], files["ctx"])
        add_debugfs_file(cmds, vr, "/preinstall", "armsx2-appdata.tar.gz", files["armsx2_appdata"], files["ctx"])

    dbg_script = WORK / f"{name}.vendor.debugfs"
    dbg_script.write_text("\n".join(cmds) + "\n", encoding="utf-8")
    run_tool([DEBUGFS, "-w", "-f", to_cyg(dbg_script), to_cyg(ven_work)])
    run_allow([E2FSCK, "-f", "-y", to_cyg(ven_work)], allow=(0, 1))
    run_tool([E2FSCK, "-f", "-n", to_cyg(ven_work)])

    with img.open("r+b") as f, ven_work.open("rb") as vf:
        f.seek(BOOT_OFF)
        f.write(new_boot)
        f.seek(VEN_OFF)
        rem = VEN_SIZE
        while rem:
            d = vf.read(min(CHUNK, rem))
            f.write(d)
            rem -= len(d)
        f.flush()
        os.fsync(f.fileno())

    ven_work.unlink(missing_ok=True)
    dbg_script.unlink(missing_ok=True)

    h = hashlib.sha256()
    with img.open("rb") as f:
        vr = Ext4Reader(f, VEN_OFF)
        for p in (
            "/etc/init/free-swap.rc",
            "/bin/h700-ps2-tune.sh",
            "/preinstall/armsx2-nightly.apk",
            "/preinstall/armsx2-appdata.tar.gz",
        ):
            assert find_ino(vr, p) is not None, f"{name}: missing vendor {p}"
        f.seek(BOOT_OFF)
        b_chk = d2.parse_boot_v2(f.read(BOOT_SIZE))
        ents = {n: d for n, _, d in d2.unpack_cpio_newc(zlib.decompress(b_chk["ramdisk_gz"], 16 + zlib.MAX_WBITS))}
        assert ents["grow/h700-initial-setup.sh"] == init_sh_bytes

        f.seek(0)
        while d := f.read(CHUNK):
            h.update(d)

    sha = h.hexdigest()
    sz = img.stat().st_size
    (OUT_DIR / f"{name}.sha256").write_text(f"{sha} *{name}\n", encoding="utf-8")
    print(f"OK {name}: size={sz} ({sz / (1024**3):.2f} GiB) sha256={sha} ({time.time() - t0:.1f}s)", flush=True)
    return {"image": name, "size": sz, "sha256": sha}


def compress_one(img_name: str) -> dict:
    t0 = time.time()
    src = OUT_DIR / img_name
    dst = OUT_DIR / (src.stem + ".zip")
    tmp = OUT_DIR / (src.stem + ".zip.tmp")
    if tmp.exists():
        tmp.unlink()
    with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1, allowZip64=True) as zf:
        zf.write(src, arcname=img_name)
    for _ in range(15):
        try:
            if dst.exists():
                dst.unlink()
            os.replace(tmp, dst)
            break
        except PermissionError:
            time.sleep(1.0)
    else:
        os.replace(tmp, dst)
    sz = dst.stat().st_size
    dt = time.time() - t0
    print(f"ZIP OK: {dst.name} ({sz / (1024**3):.2f} GiB, {sz} bytes) in {dt:.1f}s", flush=True)
    return {"zip": dst.name, "zip_size": sz}


def main() -> None:
    t_all = time.time()
    files = prepare_payload()
    results = [patch_one_image(name, files) for name in IMAGES]

    shutil.rmtree(WORK, ignore_errors=True)
    print(f"Cleaned up {WORK}", flush=True)

    print("Compressing 7 H700 PS2-optimized images into .zip archives...", flush=True)
    with concurrent.futures.ProcessPoolExecutor(max_workers=3) as ex:
        zip_results = list(ex.map(compress_one, IMAGES))

    for r, zr in zip(results, zip_results):
        r.update(zr)

    manifest = ROOT / "H700-PS2-OPT-20261123.manifest.json"
    manifest.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(f"ALL DONE in {time.time() - t_all:.1f}s -> {manifest}", flush=True)


if __name__ == "__main__":
    main()
