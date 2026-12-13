"""同步修复全部 7 个 H700 镜像：
1. 修复 boot ramdisk 中 grow-userdata.sh 在缩容后阻断启动的问题（记录日志并在扩容失败时继续使用现有 14 GiB userdata 启动）。
2. 在 system/bin/su 注入仅响应 /system/bin/setup.sh 的安全占位脚本，消除 LineageSetupWizard 首次初始化时的 "Cannot run program su" 报错。
"""
import hashlib
import json
import os
import subprocess
import sys
import time
import zlib
from pathlib import Path

from build_h700_repaired_images import reader_class, sparse_file
from h700_paths import OUTPUT_DIR, ROOT, WORK_DIR, e2fsprogs_bin_dir, find_tool
from lib import boot_tools as d2

OUT_DIR = OUTPUT_DIR
WORK = WORK_DIR / "h700-boot-su-fix"
CYG_BIN = e2fsprogs_bin_dir() or Path(".")
DEBUGFS = find_tool("E2FSPROGS_DEBUGFS", "debugfs.exe" if os.name == "nt" else "debugfs", e2fsprogs_bin_dir())
E2FSCK = find_tool("E2FSPROGS_E2FSCK", "e2fsck.exe" if os.name == "nt" else "e2fsck", e2fsprogs_bin_dir())

IMAGES = [
    "GammaOS-H700-rgsp.img",
    "GammaOS-H700-rg34xx.img",
    "GammaOS-H700-rg34xxsp.img",
    "GammaOS-H700-rg34xxsp-2GB.img",
    "GammaOS-H700-rg35xxh.img",
    "GammaOS-H700-rg35xxsp.img",
    "GammaOS-H700-rg28xx.img",
]

BOOT_OFF = 155189248
BOOT_SIZE = 67108864
SYS_OFF = 222298112
SYS_SIZE = 8589934592
CHUNK = 8 * 1024 * 1024

NEW_GROW_SH = """#!/bin/sh
# Before any TF1 partition is mounted. Never formats or migrates a card.
export PATH=/bin:/sbin:/usr/bin:/usr/sbin
disk=${1:?TF1 device required}
data=${disk}p7
helper=/grow/free-grow-userdata-gpt
GLOG=/tmp/grow-userdata.log
{
    echo "[grow-userdata] start disk=$disk"
    rc=0
    "$helper" --check "$disk" || rc=$?
    echo "[grow-userdata] --check rc=$rc"
    case "$rc" in
        0) ;;
        4)
            rc=0
            "$helper" --apply "$disk" || rc=$?
            echo "[grow-userdata] --apply rc=$rc"
            case "$rc" in
                0) ;;
                4) sync; reboot -f; exit 1 ;;
                *) echo "[grow-userdata] WARN: apply failed rc=$rc, continuing"; exit 0 ;;
            esac
            ;;
        *) echo "[grow-userdata] WARN: check failed rc=$rc, continuing"; exit 0 ;;
    esac
    rc=0
    "$helper" --check-volume "$data" || rc=$?
    echo "[grow-userdata] --check-volume rc=$rc"
    case "$rc" in 0) exit 0 ;; 4) ;; *) echo "[grow-userdata] WARN: check-volume rc=$rc, continuing"; exit 0 ;; esac
    rc=0
    /grow/e2fsck_static -f -p "$data" || rc=$?
    echo "[grow-userdata] e2fsck -p rc=$rc"
    case "$rc" in
        0|1) ;;
        *)
            rc=0
            /grow/e2fsck_static -f -y "$data" || rc=$?
            echo "[grow-userdata] e2fsck -y rc=$rc"
            case "$rc" in
                0|1|2) ;;
                *) echo "[grow-userdata] WARN: e2fsck rc=$rc, continuing"; exit 0 ;;
            esac
            ;;
    esac
    /grow/free-resize2fs-static "$data" || { echo "[grow-userdata] WARN: resize2fs failed"; exit 0; }
    "$helper" --check-volume "$data" || true
    sync
} >"$GLOG" 2>&1
exit 0
""".encode("utf-8")

SU_STUB = """#!/system/bin/sh
# Benign stub for LineageSetupWizard ("Configuring GammaOS Core..."):
# h700-initial-setup.service already runs setup.sh as root in the background.
case "$*" in
    *"/system/bin/setup.sh"*)
        echo "Configuring GammaOS Core..."
        exit 0
        ;;
esac
if [ "$#" -eq 0 ]; then
    read -r line || true
    case "$line" in
        *"/system/bin/setup.sh"*)
            echo "Configuring GammaOS Core..."
            exit 0
            ;;
    esac
fi
exit 1
""".encode("utf-8")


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


def patch_boot_bytes(boot_raw: bytes) -> bytes:
    parsed = d2.parse_boot_v2(boot_raw)
    entries = d2.unpack_cpio_newc(zlib.decompress(parsed["ramdisk_gz"], 16 + zlib.MAX_WBITS))
    new_entries = []
    found_grow = False
    found_init = False
    for name, meta, data in entries:
        if name == "grow/grow-userdata.sh":
            data = NEW_GROW_SH
            found_grow = True
        elif name == "init":
            txt = data.decode("utf-8")
            if "/tmp/grow-userdata.log" not in txt:
                target = 'touch "$LOG"\n'
                repl = 'touch "$LOG"\ncat /tmp/grow-userdata.log >> "$LOG" 2>/dev/null || true\n'
                assert target in txt, "Missing touch $LOG in ramdisk init"
                txt = txt.replace(target, repl, 1)
                data = txt.encode("utf-8")
            found_init = True
        new_entries.append((name, meta, data))
    assert found_grow and found_init
    new_cpio = d2.pack_cpio_newc(new_entries)
    comp = zlib.compressobj(9, zlib.DEFLATED, 16 + zlib.MAX_WBITS)
    new_rd_gz = comp.compress(new_cpio) + comp.flush()
    rebuilt = d2.rebuild_boot_v2(parsed, parsed["cmdline"], new_rd_gz)
    assert len(rebuilt) <= BOOT_SIZE
    return rebuilt + b"\x00" * (BOOT_SIZE - len(rebuilt))


def find_ino(reader, path: str) -> int | None:
    ino = 2
    for part in [p for p in path.split("/") if p]:
        found = None
        for name, cino, _ in reader.list_dir(ino):
            if name == part:
                found = cino
                break
        if found is None:
            return None
        ino = found
    return ino


def patch_image(name: str, su_file: Path, ctx_file: Path) -> dict:
    img = OUT_DIR / name
    assert img.exists(), f"Missing {img}"

    with img.open("rb") as f:
        f.seek(BOOT_OFF)
        boot_raw = f.read(BOOT_SIZE)
    new_boot = patch_boot_bytes(boot_raw)

    sys_work = WORK / f"{name}.system.ext4"
    dump_sparse_slice(img, SYS_OFF, SYS_SIZE, sys_work)

    Ext4Reader = reader_class()
    with sys_work.open("rb") as f:
        has_su = find_ino(Ext4Reader(f, 0), "/system/bin/su") is not None

    dbg_script = WORK / f"{name}.debugfs"
    cmds = ["cd /system/bin"]
    if has_su:
        cmds.append("rm su")
    cmds.extend([
        f"write {to_cyg(su_file)} su",
        "sif su mode 0100755",
        "sif su uid 0",
        "sif su gid 0",
        f"ea_set -f {to_cyg(ctx_file)} su security.selinux",
    ])
    dbg_script.write_text("\n".join(cmds) + "\n", encoding="utf-8")
    run_tool([DEBUGFS, "-w", "-f", to_cyg(dbg_script), to_cyg(sys_work)])
    run_tool([E2FSCK, "-f", "-n", to_cyg(sys_work)])

    with img.open("r+b") as f, sys_work.open("rb") as sf:
        f.seek(BOOT_OFF)
        f.write(new_boot)
        f.seek(SYS_OFF)
        rem = SYS_SIZE
        while rem:
            d = sf.read(min(CHUNK, rem))
            f.write(d)
            rem -= len(d)
        f.flush()

    sys_work.unlink()
    dbg_script.unlink()

    # Verify readback
    h = hashlib.sha256()
    with img.open("rb") as f:
        r = Ext4Reader(f, SYS_OFF)
        su_ino = find_ino(r, "/system/bin/su")
        assert su_ino is not None, f"{name}: /system/bin/su missing"
        assert r.read_file(su_ino) == SU_STUB, f"{name}: /system/bin/su mismatch"

        f.seek(BOOT_OFF)
        chk_boot = d2.parse_boot_v2(f.read(BOOT_SIZE))
        chk_entries = {n: d for n, _, d in d2.unpack_cpio_newc(zlib.decompress(chk_boot["ramdisk_gz"], 16 + zlib.MAX_WBITS))}
        assert chk_entries["grow/grow-userdata.sh"] == NEW_GROW_SH, f"{name}: grow-userdata.sh mismatch"

        f.seek(0)
        while True:
            d = f.read(CHUNK)
            if not d:
                break
            h.update(d)

    sha = h.hexdigest()
    (OUT_DIR / f"{name}.sha256").write_text(f"{sha} *{name}\n", encoding="utf-8")
    return {"image": name, "size": img.stat().st_size, "sha256": sha}


def main() -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    su_file = WORK / "su"
    su_file.write_bytes(SU_STUB)
    ctx_file = WORK / "system_file.ctx"
    ctx_file.write_bytes(b"u:object_r:system_file:s0\x00")

    t0 = time.time()
    results = []
    for name in IMAGES:
        t1 = time.time()
        res = patch_image(name, su_file, ctx_file)
        results.append(res)
        print(f"OK {name}: sha256={res['sha256']} ({time.time() - t1:.1f}s)", flush=True)

    manifest = ROOT / "H700-BOOT-SU-FIX-20261119.manifest.json"
    manifest.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(f"ALL DONE in {time.time() - t0:.1f}s -> {manifest}", flush=True)


if __name__ == "__main__":
    main()
