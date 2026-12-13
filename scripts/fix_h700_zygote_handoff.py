"""同步修复 H700 机型镜像中缺失的 ro.crypto.state / nonencrypted 交接与 vendor init.h700.rc 冲突。"""
import hashlib
import json
import os
import shutil
import subprocess
import time
from pathlib import Path

from build_h700_repaired_images import reader_class, sparse_file
from h700_paths import OUTPUT_DIR, ROOT, WORK_DIR, e2fsprogs_bin_dir, find_tool

OUT_DIR = OUTPUT_DIR
WORK = WORK_DIR / "h700-zygote-fix"
CYG_BIN = e2fsprogs_bin_dir() or Path(".")
DEBUGFS = find_tool("E2FSPROGS_DEBUGFS", "debugfs.exe" if os.name == "nt" else "debugfs", e2fsprogs_bin_dir())
E2FSCK = find_tool("E2FSPROGS_E2FSCK", "e2fsck.exe" if os.name == "nt" else "e2fsck", e2fsprogs_bin_dir())

MODELS = ["rgsp", "rg34xx", "rg35xxh", "rg35xxsp", "rg28xx"]
SYS_OFF = 222298112
SYS_SIZE = 8589934592
VEN_OFF = 8812232704
VEN_SIZE = 2147483648
CHUNK = 8 * 1024 * 1024

FREE_SOURCE64_RC = """# The retained H700 handoff mounts data before policy, unlike stock first stage.
# Restore only its root label before logd or the later filesystem operations.
on early-init
    restorecon /data

# Preserve the accepted BSP font initialization workaround before zygote starts.
on load_persist_props_action && property:ro.free.source64.round=2
    setprop persist.sys.boot.first true

# The fresh tmpfs /dev already carries devpts; no duplicate post-fs-data mount.

on late-fs
    # ramdisk 已挂载明文 userdata，不得再次 fsck 或重复挂载。
    setprop ro.crypto.state unencrypted
    trigger nonencrypted
"""

VENDOR_INIT_H700_RC = """on early-init
    # This BSP checks that the property exists before checking /proc/modules.
    setprop wlan.driver.status unloaded
    chown root root /dev/binder
    chown root root /dev/hwbinder
    chown root root /dev/vndbinder
    chmod 0666 /dev/binder
    chmod 0666 /dev/hwbinder
    chmod 0666 /dev/vndbinder

# userdata is mounted by ramdisk; plaintext boot state is handled by system init.

on post-fs-data
    mkdir /data/vendor/h700 0770 system system

# Load the H700-specific RTL8821CS module during Android bring-up. The
# framework HAL will observe the already loaded module through /proc/modules
# when Wi-Fi is enabled, while the kernel gets its normal SDIO probe path.
on boot
    insmod /vendor/modules/8821cs.ko if2name=p2p0
"""


def to_cyg(p: Path) -> str:
    s = str(p.resolve()).replace("\\", "/")
    return f"/cygdrive/{s[0].lower()}{s[2:]}"


def run_tool(cmd: list[str]) -> None:
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(f"Command failed ({res.returncode}): {' '.join(cmd)}\n{res.stdout}\n{res.stderr}")


def dump_sparse_slice(src: Path, off: int, size: int, dst: Path) -> None:
    with src.open("rb") as f, dst.open("wb") as out:
        sparse_file(out)
        f.seek(off)
        rem = size
        while rem:
            d = f.read(min(CHUNK, rem))
            if not d:
                raise EOFError(f"Unexpected EOF reading {src} at {off}")
            if d == bytes(len(d)):
                out.seek(len(d), os.SEEK_CUR)
            else:
                out.write(d)
            rem -= len(d)
        out.truncate(size)


def patch_model(model: str) -> dict:
    src_img = OUT_DIR / f"GammaOS-H700-{model}-repaired-20261116_exp.img"
    dst_img = OUT_DIR / f"GammaOS-H700-{model}-repaired-20261118_exp.img"
    partial = dst_img.with_suffix(".img.partial")
    assert src_img.exists(), f"Missing {src_img}"
    assert not dst_img.exists() and not partial.exists(), f"Refusing to overwrite {dst_img}"

    sys_src = ROOT / f"extracted/h700_work/gammaos_h700_FreeOS-H700-{model}_system.ext4"
    assert sys_src.exists(), f"Missing {sys_src}"
    sys_work = WORK / f"{model}.system.ext4"
    shutil.copyfile(sys_src, sys_work)

    ven_work = WORK / f"{model}.vendor.ext4"
    dump_sparse_slice(src_img, VEN_OFF, VEN_SIZE, ven_work)

    sys_ctx = WORK / "system_file.ctx"
    sys_ctx.write_bytes(b"u:object_r:system_file:s0\x00")
    ven_ctx = WORK / "vendor_configs_file.ctx"
    ven_ctx.write_bytes(b"u:object_r:vendor_configs_file:s0\x00")

    fsrc_file = WORK / "free-source64-startup.rc"
    fsrc_file.write_bytes(FREE_SOURCE64_RC.encode("utf-8"))
    vh_file = WORK / "init.h700.rc"
    vh_file.write_bytes(VENDOR_INIT_H700_RC.encode("utf-8"))

    sys_cmds = WORK / f"{model}.sys.debugfs"
    sys_cmds.write_bytes(
        (
            "cd /\n"
            "rm system/etc/init/free-source64-startup.rc\n"
            "cd /system/etc/init\n"
            f"write {to_cyg(fsrc_file)} free-source64-startup.rc\n"
            "sif free-source64-startup.rc mode 0100644\n"
            "sif free-source64-startup.rc uid 0\n"
            "sif free-source64-startup.rc gid 0\n"
            f"ea_set -f {to_cyg(sys_ctx)} free-source64-startup.rc security.selinux\n"
        ).encode("utf-8")
    )
    run_tool([DEBUGFS, "-w", "-f", to_cyg(sys_cmds), to_cyg(sys_work)])
    run_tool([E2FSCK, "-f", "-n", to_cyg(sys_work)])

    ven_cmds = WORK / f"{model}.ven.debugfs"
    ven_cmds.write_bytes(
        (
            "cd /\n"
            "rm etc/init/init.h700.rc\n"
            "cd /etc/init\n"
            f"write {to_cyg(vh_file)} init.h700.rc\n"
            "sif init.h700.rc mode 0100644\n"
            "sif init.h700.rc uid 0\n"
            "sif init.h700.rc gid 0\n"
            f"ea_set -f {to_cyg(ven_ctx)} init.h700.rc security.selinux\n"
        ).encode("utf-8")
    )
    run_tool([DEBUGFS, "-w", "-f", to_cyg(ven_cmds), to_cyg(ven_work)])
    run_tool([E2FSCK, "-f", "-n", to_cyg(ven_work)])

    total_size = src_img.stat().st_size
    sys_len = sys_work.stat().st_size
    assert sys_len <= SYS_SIZE

    with src_img.open("rb") as src, sys_work.open("rb") as sf, ven_work.open("rb") as vf, partial.open("wb") as out:
        sparse_file(out)
        # Copy 0 .. SYS_OFF
        rem = SYS_OFF
        while rem:
            d = src.read(min(CHUNK, rem))
            if d == bytes(len(d)):
                out.seek(len(d), os.SEEK_CUR)
            else:
                out.write(d)
            rem -= len(d)
        # Write patched system.ext4 (zero-pad remainder up to SYS_SIZE)
        out.seek(SYS_OFF)
        while d := sf.read(CHUNK):
            if d == bytes(len(d)):
                out.seek(len(d), os.SEEK_CUR)
            else:
                out.write(d)
        # Copy gap between SYS_OFF + SYS_SIZE and VEN_OFF (none, SYS_OFF+SYS_SIZE == VEN_OFF)
        assert SYS_OFF + SYS_SIZE == VEN_OFF
        out.seek(VEN_OFF)
        while d := vf.read(CHUNK):
            if d == bytes(len(d)):
                out.seek(len(d), os.SEEK_CUR)
            else:
                out.write(d)
        # Copy userdata & trailing bytes (VEN_OFF + VEN_SIZE .. total_size)
        src.seek(VEN_OFF + VEN_SIZE)
        out.seek(VEN_OFF + VEN_SIZE)
        rem = total_size - (VEN_OFF + VEN_SIZE)
        while rem:
            d = src.read(min(CHUNK, rem))
            if d == bytes(len(d)):
                out.seek(len(d), os.SEEK_CUR)
            else:
                out.write(d)
            rem -= len(d)
        out.truncate(total_size)
        out.flush()
        os.fsync(out.fileno())

    # Verify patched files in partial image + compute full SHA-256
    ext4 = reader_class()
    with partial.open("rb") as h:
        sys_r = ext4(h, SYS_OFF)
        rc_s = sys_r.read_file(sys_r.lookup("/system/etc/init/free-source64-startup.rc")).decode("utf-8")
        assert "setprop ro.crypto.state unencrypted" in rc_s and "trigger nonencrypted" in rc_s
        ven_r = ext4(h, VEN_OFF)
        rc_v = ven_r.read_file(ven_r.lookup("/etc/init/init.h700.rc")).decode("utf-8")
        assert "mount_all" not in rc_v

    digest = hashlib.sha256()
    with partial.open("rb") as h:
        while d := h.read(CHUNK):
            digest.update(d)
    img_sha = digest.hexdigest()
    partial.rename(dst_img)
    dst_img.with_suffix(".img.sha256").write_text(f"{img_sha} *{dst_img.name}\n", encoding="utf-8")

    manifest_src = json.loads(src_img.with_suffix(".img.manifest.json").read_text(encoding="utf-8"))
    manifest_src["source_repaired_20261116"] = str(src_img)
    manifest_src["output"] = str(dst_img)
    manifest_src["sha256"] = img_sha
    manifest_src["zygote_handoff_fix"] = {
        "system_rc": "/system/etc/init/free-source64-startup.rc",
        "vendor_rc": "/etc/init/init.h700.rc",
        "ro_crypto_state": "unencrypted",
        "trigger_nonencrypted": True,
        "removed_vendor_mount_all_late": True,
    }
    dst_img.with_suffix(".img.manifest.json").write_text(json.dumps(manifest_src, indent=2) + "\n", encoding="utf-8")

    sys_work.unlink(missing_ok=True)
    ven_work.unlink(missing_ok=True)
    print(f"OK {model}: {dst_img.name} sha256={img_sha}", flush=True)
    return {"model": model, "output": str(dst_img), "sha256": img_sha}


if __name__ == "__main__":
    WORK.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    results = [patch_model(m) for m in MODELS]
    (ROOT / "H700-REPAIRED-IMAGES-20261118.manifest.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    print(f"ALL_DONE in {time.time() - t0:.1f}s", flush=True)
