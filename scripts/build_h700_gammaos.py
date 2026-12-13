"""Build an experimental Allwinner H700 GammaOS Core image referencing D:\\Workspace\\FreeOS.

Combines:
- H700 per-model hardware boot chain (boot0, TOC1, p4 4.9.170 kernel + patched ramdisk + DTB),
  H700 vendor (p6, Mali-G31 MP2 HAL), clean userdata (p7), and MBR/GPT from FreeOS-H700-<model>.img
- GammaOS Core Beta 3 (Android 13 / LineageOS 20 TV GSI) system.ext4 from GammaOS_Core_Beta3_TSP.img
- Expands system.ext4 via e2fsck + resize2fs (original has only 13 free inodes)
- Patches p4 ramdisk /init to mount writable tmpfs on /android-root/linkerconfig and
  /android-root/metadata before switch_root (prevents Android 13 early-init EROFS crash)
- Injects FreeOS /default.prop, /system/etc/prop.default (ro.vndk.version=29, ro.zygote=zygote64_32,
  low_ram, Bionic/Dalvik props), H700 init .rc files, and /system/bin/free-power-release
"""

import argparse
import gzip
import hashlib
import shutil
import struct
import subprocess
from pathlib import Path

from fix_h700_android13_boot import patch_ramdisk as complete_android13_first_stage
from fix_h700_property_handoff import transform as complete_android13_property_handoff
from fix_h700_gralloc import transform as complete_h700_graphics_properties
from fix_h700_thermal_manifest import transform as complete_h700_thermal_manifest
from fix_h700_controls_display import transform as complete_h700_controls_display
from fix_h700_native_input import transform as complete_h700_native_input
from fix_h700_keyboard_initial_setup import transform as complete_h700_keyboard_initial_setup

from h700_paths import OUTPUT_DIR as OUT_DIR
from h700_paths import RESOURCES_DIR, WORK_DIR as BASE_WORK_DIR, e2fsprogs_bin_dir, find_tool

FREEOS_OUT = RESOURCES_DIR / "images" / "freeos"
GAMMAOS_TSP_IMG = RESOURCES_DIR / "images" / "GammaOS_Core_Beta3_TSP.img"
TSP_SYS_SRC = BASE_WORK_DIR / "tsp_system.ext4"
WORK_DIR = BASE_WORK_DIR / "h700_work"

CYG_BIN = e2fsprogs_bin_dir() or Path(".")
DEBUGFS = find_tool("E2FSPROGS_DEBUGFS", "debugfs.exe" if os.name == "nt" else "debugfs", e2fsprogs_bin_dir())
E2FSCK = find_tool("E2FSPROGS_E2FSCK", "e2fsck.exe" if os.name == "nt" else "e2fsck", e2fsprogs_bin_dir())
RESIZE2FS = find_tool("E2FSPROGS_RESIZE2FS", "resize2fs.exe" if os.name == "nt" else "resize2fs", e2fsprogs_bin_dir())

H700_MODELS = ["rg34xxsp", "rgsp", "rg34xx", "rg35xxh", "rg35xxsp", "rg28xx"]

P4_OFF = 0x9400000
P4_SIZE = 0x4000000
P5_OFF = 0xD400000
P5_SIZE = 0x200000000
CHUNK = 32 * 1024 * 1024
BUILD_VERSION_TAG = "v2_h700_linkerconfig_props_resize\n"

FREEOS_INIT_RCS = [
    "h700_fix63_graphics.rc",
    "free-source64-startup.rc",
    "h700-usb-configfs.rc",
    "h700-single-console.rc",
    "h700-media-compat.rc",
    "free-power-release.rc",
]


def to_cyg(p: Path) -> str:
    s = str(p.resolve()).replace("\\", "/")
    if len(s) >= 2 and s[1] == ":":
        return f"/cygdrive/{s[0].lower()}{s[2:]}"
    return s


def copy_range(src_f, src_off: int, dst_f, dst_off: int, length: int) -> None:
    src_f.seek(src_off)
    dst_f.seek(dst_off)
    rem = length
    while rem > 0:
        buf = src_f.read(min(CHUNK, rem))
        if not buf:
            raise EOFError(f"Unexpected EOF at {src_f.tell()}")
        dst_f.write(buf)
        rem -= len(buf)


def run_tool(cmd: list[str], allow_rc: tuple[int, ...] = (0,)) -> subprocess.CompletedProcess:
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode not in allow_rc:
        raise RuntimeError(f"{cmd[0]} failed (rc={res.returncode}):\n{res.stdout}\n{res.stderr}")
    return res


def ensure_tsp_system(gammaos_img: Path, out_ext4: Path) -> Path:
    """Extract system.ext4 from GammaOS_Core_Beta3_TSP.img super.fex if missing."""
    if out_ext4.exists() and out_ext4.stat().st_size > 1_000_000_000:
        return out_ext4
    if not gammaos_img.exists():
        raise FileNotFoundError(f"Missing both {out_ext4} and {gammaos_img}")

    print(f"Extracting system partition from {gammaos_img} -> {out_ext4}...")
    out_ext4.parent.mkdir(parents=True, exist_ok=True)
    with open(gammaos_img, "rb") as f:
        hdr = f.read(1024)
        assert hdr[:8] == b"IMAGEWTY", "Invalid IMAGEWTY magic"
        num_files = struct.unpack_from("<I", hdr, 0x3C)[0]
        super_off = None
        for idx in range(num_files):
            f.seek(1024 + idx * 1024)
            raw = f.read(1024)
            name = raw[36:292].split(b"\x00")[0].decode("ascii", "replace").split("/")[-1]
            if name == "super.fex":
                super_off = struct.unpack_from("<QQQ", raw, 0x124)[2]
                break
        if super_off is None:
            raise RuntimeError(f"super.fex not found in {gammaos_img}")

        f.seek(super_off)
        magic, maj, _, f_hdr, c_hdr, blk_sz, _, tot_chks, _ = struct.unpack("<IHHHH4I", f.read(28))
        assert magic == 0xED26FF3A and maj == 1, f"Bad sparse header: 0x{magic:08x}"

        f.seek(super_off + f_hdr)
        head_raw = bytearray()
        for _ in range(tot_chks):
            ck = f.read(c_hdr)
            ctyp, _, cblks, csz = struct.unpack("<HHII", ck[:12])
            dlen = csz - c_hdr
            if len(head_raw) < 65536:
                if ctyp == 0xCAC1:
                    head_raw.extend(f.read(dlen))
                elif ctyp == 0xCAC2:
                    fill = f.read(4) * (blk_sz // 4)
                    if dlen > 4:
                        f.seek(dlen - 4, 1)
                    head_raw.extend(fill * cblks)
                elif ctyp == 0xCAC3:
                    head_raw.extend(b"\x00" * (cblks * blk_sz))
                else:
                    f.seek(dlen, 1)
            else:
                break

        lp_geom_mag = struct.unpack_from("<I", head_raw, 0x1000)[0]
        assert lp_geom_mag == 0x616C4467, f"Bad LP geometry magic: 0x{lp_geom_mag:08x}"
        lp_off = next(
            (c for c in (0x2000, 0x3000, 0x4000, 0x5000) if struct.unpack_from("<I", head_raw, c)[0] == 0x414C5030),
            None,
        )
        assert lp_off is not None, "LP metadata header not found"
        hsz = struct.unpack_from("<I", head_raw, lp_off + 8)[0]
        p_off, p_cnt, p_esz, e_off, _, e_esz = struct.unpack_from("<6I", head_raw, lp_off + 80)
        base = lp_off + hsz
        sys_off = sys_len = None
        for pi in range(p_cnt):
            pe = head_raw[base + p_off + pi * p_esz : base + p_off + (pi + 1) * p_esz]
            pname = pe[:36].split(b"\x00")[0].decode("ascii", "replace")
            _, f_ext, n_ext, _ = struct.unpack_from("<4I", pe, 36)
            if pname == "system":
                assert n_ext == 1, f"Expected contiguous system extent, got {n_ext}"
                ee = head_raw[base + e_off + f_ext * e_esz : base + e_off + (f_ext + 1) * e_esz]
                nsec, ttyp, tdata, _ = struct.unpack_from("<QIQI", ee, 0)
                assert ttyp == 0
                sys_off = tdata * 512
                sys_len = nsec * 512
                break
        if sys_off is None or sys_len is None:
            raise RuntimeError("LP 'system' partition not found")

        sys_end = sys_off + sys_len
        f.seek(super_off + f_hdr)
        cur_pos = 0
        zero_blk = b"\x00" * (1024 * 1024)
        with open(out_ext4, "wb") as out_f:
            for _ in range(tot_chks):
                ck = f.read(c_hdr)
                ctyp, _, cblks, csz = struct.unpack("<HHII", ck[:12])
                chunk_bytes = cblks * blk_sz
                chunk_end = cur_pos + chunk_bytes
                dlen = csz - c_hdr
                if chunk_end <= sys_off or cur_pos >= sys_end:
                    if dlen > 0:
                        f.seek(dlen, 1)
                else:
                    s_lo = max(cur_pos, sys_off) - cur_pos
                    s_hi = min(chunk_end, sys_end) - cur_pos
                    take = s_hi - s_lo
                    if ctyp == 0xCAC1:
                        if s_lo:
                            f.seek(s_lo, 1)
                        rem = take
                        while rem > 0:
                            buf = f.read(min(CHUNK, rem))
                            out_f.write(buf)
                            rem -= len(buf)
                        if chunk_bytes - s_hi:
                            f.seek(chunk_bytes - s_hi, 1)
                    elif ctyp == 0xCAC2:
                        fill_unit = f.read(4)
                        if dlen > 4:
                            f.seek(dlen - 4, 1)
                        blk = fill_unit * (min(1024 * 1024, take) // 4)
                        rem = take
                        while rem > 0:
                            w = min(len(blk), rem)
                            out_f.write(blk[:w])
                            rem -= w
                    elif ctyp == 0xCAC3:
                        rem = take
                        while rem > 0:
                            w = min(len(zero_blk), rem)
                            out_f.write(zero_blk[:w])
                            rem -= w
                cur_pos = chunk_end
                if cur_pos >= sys_end:
                    break
    assert out_ext4.stat().st_size == sys_len, f"Size mismatch: {out_ext4.stat().st_size} != {sys_len}"
    print(f"Extracted {out_ext4} ({sys_len} bytes)")
    return out_ext4


def extract_freeos_assets(base_img: Path, assets_dir: Path) -> None:
    """Extract default.prop, H700 init scripts, and free-power-release from FreeOS base P5."""
    assets_dir.mkdir(parents=True, exist_ok=True)
    free_p5_tmp = WORK_DIR / f"_free_p5_{base_img.stem}.ext4"
    with open(base_img, "rb") as sf:
        sf.seek(P5_OFF + 1024)
        sb = sf.read(1024)
        s_blocks_lo, s_log_bsz = struct.unpack_from("<I20xI", sb, 4)
        s_blocks_hi = struct.unpack_from("<I", sb, 0x150)[0]
        ext4_len = (s_blocks_lo | (s_blocks_hi << 32)) * (1024 << s_log_bsz)
        assert 256 * 1024 * 1024 <= ext4_len <= P5_SIZE, f"Unexpected FreeOS ext4 size: {ext4_len}"
        with open(free_p5_tmp, "wb") as df:
            copy_range(sf, P5_OFF, df, 0, ext4_len)

    dump_cmds = [f"dump /default.prop {to_cyg(assets_dir / 'default.prop')}"]
    for rc in FREEOS_INIT_RCS:
        dump_cmds.append(f"dump /system/etc/init/{rc} {to_cyg(assets_dir / rc)}")
    dump_cmds.append(f"dump /system/bin/free-power-release {to_cyg(assets_dir / 'free-power-release')}")

    script = WORK_DIR / "debugfs_dump_freeos.txt"
    script.write_text("\n".join(dump_cmds) + "\n", encoding="utf-8")
    res = subprocess.run([DEBUGFS, "-f", to_cyg(script), str(free_p5_tmp)], capture_output=True, text=True)
    free_p5_tmp.unlink(missing_ok=True)
    if res.returncode != 0:
        raise RuntimeError(f"debugfs dump failed (rc={res.returncode}):\n{res.stdout}\n{res.stderr}")
    for req in ["default.prop", *FREEOS_INIT_RCS, "free-power-release"]:
        p = assets_dir / req
        if not p.exists() or p.stat().st_size == 0:
            raise RuntimeError(f"Failed to extract {req} from FreeOS P5 ({res.stderr})")


def prepare_gammaos_system(base_img: Path, gammaos_img: Path) -> Path:
    """Create an expanded, H700-adapted copy of GammaOS system.ext4."""
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    sys_src = ensure_tsp_system(gammaos_img, TSP_SYS_SRC)
    sys_img = WORK_DIR / f"gammaos_h700_{base_img.stem}_system.ext4"
    marker = WORK_DIR / f"gammaos_h700_{base_img.stem}_system.done"
    if marker.exists() and sys_img.exists() and marker.read_text(encoding="utf-8") == BUILD_VERSION_TAG:
        print(f"Using cached {sys_img}")
        return sys_img

    assets_dir = WORK_DIR / f"freeos_assets_{base_img.stem}"
    extract_freeos_assets(base_img, assets_dir)

    print(f"Copying {sys_src} -> {sys_img}...")
    shutil.copyfile(sys_src, sys_img)

    # Expand ext4 to 3584M so debugfs has free blocks and inodes (original has only 13 free inodes)
    run_tool([E2FSCK, "-f", "-y", str(sys_img)], allow_rc=(0, 1))
    run_tool([RESIZE2FS, str(sys_img), "3584M"])

    sys_ctx = WORK_DIR / "system_file.ctx"
    sys_ctx.write_bytes(b"u:object_r:system_file:s0\x00")
    rootfs_ctx = WORK_DIR / "rootfs_file.ctx"
    rootfs_ctx.write_bytes(b"u:object_r:rootfs:s0\x00")

    def_prop_bytes = (assets_dir / "default.prop").read_bytes()
    prop_default_host = WORK_DIR / "prop.default"
    prop_default_host.write_bytes(def_prop_bytes)

    cmds = [
        "rm /system/etc/init/gammaos-h700-handoff.rc",
        "rm /default.prop",
        "cd /",
        f"write {to_cyg(assets_dir / 'default.prop')} default.prop",
        "sif /default.prop mode 0100644",
        "sif /default.prop uid 0",
        "sif /default.prop gid 0",
        f"ea_set -f {to_cyg(rootfs_ctx)} /default.prop security.selinux",
        "rm /system/etc/prop.default",
        "cd /system/etc",
        f"write {to_cyg(prop_default_host)} prop.default",
        "sif /system/etc/prop.default mode 0100644",
        "sif /system/etc/prop.default uid 0",
        "sif /system/etc/prop.default gid 0",
        f"ea_set -f {to_cyg(sys_ctx)} /system/etc/prop.default security.selinux",
    ]
    for rc in FREEOS_INIT_RCS:
        target = f"/system/etc/init/{rc}"
        cmds.extend([
            f"rm {target}",
            "cd /system/etc/init",
            f"write {to_cyg(assets_dir / rc)} {rc}",
            f"sif {target} mode 0100644",
            f"sif {target} uid 0",
            f"sif {target} gid 0",
            f"ea_set -f {to_cyg(sys_ctx)} {target} security.selinux",
        ])

    fpr_target = "/system/bin/free-power-release"
    cmds.extend([
        f"rm {fpr_target}",
        "cd /system/bin",
        f"write {to_cyg(assets_dir / 'free-power-release')} free-power-release",
        f"sif {fpr_target} mode 0100755",
        f"sif {fpr_target} uid 0",
        f"sif {fpr_target} gid 2000",
        f"ea_set -f {to_cyg(sys_ctx)} {fpr_target} security.selinux",
    ])

    script_path = WORK_DIR / "debugfs_h700_sys.txt"
    script_path.write_bytes(("\n".join(cmds) + "\n").encode("utf-8"))
    run_tool([DEBUGFS, "-w", "-f", to_cyg(script_path), str(sys_img)])

    run_tool([E2FSCK, "-f", "-n", str(sys_img)])
    print(f"e2fsck OK on {sys_img.name}")
    marker.write_text(BUILD_VERSION_TAG, encoding="utf-8")
    return sys_img


def patch_ramdisk_cpio(ram_gz: bytes) -> bytes:
    """Mount tmpfs on /android-root/linkerconfig and /android-root/metadata inside p4 /init."""
    raw = gzip.decompress(ram_gz)
    pos = 0
    entries: list[tuple[bytes, bytes, bytes]] = []
    init_patched = False

    while pos + 110 <= len(raw):
        hdr = raw[pos : pos + 110]
        assert hdr[:6] == b"070701", f"Invalid CPIO newc magic at {pos}: {hdr[:6]!r}"
        filesize = int(hdr[54:62], 16)
        namesize = int(hdr[94:102], 16)
        npos = pos + 110
        name_raw = raw[npos : npos + namesize]
        name = name_raw[:-1].decode("ascii", "replace")
        dpos = (npos + namesize + 3) & ~3
        data = raw[dpos : dpos + filesize]
        pos = (dpos + filesize + 3) & ~3
        if name == "TRAILER!!!":
            break
        if name == "init":
            txt = data.decode("utf-8")
            anchor = (
                "mount -t tmpfs -o mode=0755,nosuid,nodev,noexec tmpfs /android-root/apex ||\n"
                "    fail 'unable to mount writable apex'"
            )
            inject = (
                f"{anchor}\n"
                "mkdir -p /android-root/linkerconfig /android-root/metadata\n"
                "mount -t tmpfs -o mode=0755,nosuid,nodev,noexec tmpfs /android-root/linkerconfig ||\n"
                "    fail 'unable to mount writable linkerconfig'\n"
                "mount -t tmpfs -o mode=0755,nosuid,nodev,noexec tmpfs /android-root/metadata ||\n"
                "    fail 'unable to mount writable metadata'"
            )
            assert txt.count(anchor) == 1, "Expected apex tmpfs anchor in FreeOS /init"
            txt = txt.replace(anchor, inject, 1)
            data = txt.encode("utf-8")
            hdr = bytearray(hdr)
            hdr[54:62] = f"{len(data):08x}".encode("ascii")
            hdr = bytes(hdr)
            init_patched = True
        entries.append((hdr, name_raw, data))

    assert init_patched, "Missing /init in p4 ramdisk"
    out = bytearray()
    for hdr, name_raw, data in entries:
        out.extend(hdr)
        out.extend(name_raw)
        while len(out) % 4:
            out.append(0)
        out.extend(data)
        while len(out) % 4:
            out.append(0)

    trailer_name = b"TRAILER!!!\x00"
    trailer_hdr = (
        b"070701" + b"0" * 40 + f"{1:08x}".encode("ascii") + b"0" * 40 + f"{len(trailer_name):08x}".encode("ascii") + b"0" * 8
    )
    out.extend(trailer_hdr)
    out.extend(trailer_name)
    while len(out) % 512:
        out.append(0)
    # shell ramdisk 跳过了 Android 13 first-stage，需补建强制检查的 /dev/selinux。
    ramdisk = complete_android13_first_stage(gzip.compress(bytes(out), compresslevel=6, mtime=0))
    ramdisk = complete_android13_property_handoff(ramdisk)
    ramdisk = complete_h700_graphics_properties(ramdisk)
    ramdisk = complete_h700_thermal_manifest(ramdisk)
    ramdisk = complete_h700_controls_display(ramdisk)
    ramdisk = complete_h700_native_input(ramdisk)
    return complete_h700_keyboard_initial_setup(ramdisk)


def patch_p4_boot(p4_bytes: bytes) -> bytes:
    """Patch p4 ramdisk (/linkerconfig + /metadata tmpfs) and cmdline (permissive SELinux)."""
    assert p4_bytes[:8] == b"ANDROID!", "Invalid p4 boot.img magic"
    k_sz, _, r_sz, _, s_sz, _, _, pg, hver, _ = struct.unpack_from("<10I", p4_bytes, 8)
    assert pg == 2048 and hver == 2

    def align_pg(n: int) -> int:
        return ((n + pg - 1) // pg) * pg

    dtb_sz, _ = struct.unpack_from("<IQ", p4_bytes, 1648)
    k_off = pg
    r_off = k_off + align_pg(k_sz)
    s_off = r_off + align_pg(r_sz)
    dtb_off = s_off + align_pg(s_sz)

    kernel = p4_bytes[k_off : k_off + k_sz]
    ramdisk = patch_ramdisk_cpio(p4_bytes[r_off : r_off + r_sz])
    second = p4_bytes[s_off : s_off + s_sz] if s_sz else b""
    dtb = p4_bytes[dtb_off : dtb_off + dtb_sz]

    new_total = pg + align_pg(len(kernel)) + align_pg(len(ramdisk)) + align_pg(len(second)) + align_pg(len(dtb))
    assert new_total <= len(p4_bytes), f"Patched p4 ({new_total}) exceeds {len(p4_bytes)}"

    h = hashlib.sha1()
    # v2 摘要包含 recovery_dtbo 的长度；本底座该段为空。
    assert struct.unpack_from("<I", p4_bytes, 1632)[0] == 0
    for part in (kernel, ramdisk, second, b"", dtb):
        h.update(part)
        h.update(struct.pack("<I", len(part)))
    boot_id = h.digest() + b"\x00" * 12

    old_cmd = p4_bytes[64:576].split(b"\x00", 1)[0].decode("ascii", errors="ignore")
    tokens = [
        t for t in old_cmd.split()
        if not t.startswith("selinux=")
        and not t.startswith("enforcing=")
        and not t.startswith("androidboot.selinux=")
    ]
    new_cmd_str = " ".join(["selinux=1", "enforcing=0", "androidboot.selinux=permissive", *tokens])
    new_cmd = new_cmd_str.encode("ascii")
    assert len(new_cmd) < 512, f"cmdline too long: {len(new_cmd)}"

    hdr = bytearray(p4_bytes[:pg])
    struct.pack_into("<I", hdr, 16, len(ramdisk))
    hdr[64:576] = b"\x00" * 512
    hdr[64 : 64 + len(new_cmd)] = new_cmd
    hdr[576:608] = boot_id

    out = bytearray(len(p4_bytes))
    pos = 0
    out[pos : pos + pg] = hdr
    pos += pg
    for part in (kernel, ramdisk, second, dtb):
        if part:
            out[pos : pos + len(part)] = part
            pos += align_pg(len(part))
    return bytes(out)


def build_image(src_img: Path, out_img: Path, sys_img: Path) -> None:
    if not src_img.exists():
        raise FileNotFoundError(f"Missing FreeOS base image: {src_img}")
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    total_size = src_img.stat().st_size
    sys_size = sys_img.stat().st_size
    assert sys_size <= P5_SIZE, f"system.ext4 ({sys_size}) exceeds p5 ({P5_SIZE})"

    print(f"Building {out_img} from {src_img.name}...")
    with open(src_img, "rb") as sf, open(sys_img, "rb") as syf, open(out_img, "wb") as df:
        copy_range(sf, 0, df, 0, P4_OFF)

        sf.seek(P4_OFF)
        p4_raw = sf.read(P4_SIZE)
        df.seek(P4_OFF)
        df.write(patch_p4_boot(p4_raw))

        copy_range(syf, 0, df, P5_OFF, sys_size)
        rem_p5 = P5_SIZE - sys_size
        zero_buf = b"\x00" * CHUNK
        while rem_p5 > 0:
            w = min(CHUNK, rem_p5)
            df.write(zero_buf[:w] if w < CHUNK else zero_buf)
            rem_p5 -= w

        tail_off = P5_OFF + P5_SIZE
        copy_range(sf, tail_off, df, tail_off, total_size - tail_off)

    assert out_img.stat().st_size == total_size
    print(f"Done! {out_img} ({total_size} bytes)")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build H700 GammaOS image from FreeOS base")
    parser.add_argument("--models", nargs="+", default=["rg34xxsp"], choices=H700_MODELS)
    parser.add_argument("--base-img", type=Path, help="Explicit FreeOS base image path")
    parser.add_argument("--gammaos-img", type=Path, default=GAMMAOS_TSP_IMG, help="GammaOS Core Beta3 TSP image path")
    parser.add_argument("--out-name", help="Explicit output filename under output/")
    args = parser.parse_args()

    if args.base_img:
        sys_img = prepare_gammaos_system(args.base_img, args.gammaos_img)
        stem = args.base_img.stem
        out_name = args.out_name or (stem.replace("FreeOS-", "GammaOS-", 1) + "_exp.img")
        build_image(args.base_img, OUT_DIR / out_name, sys_img)
    else:
        for m in args.models:
            src_img = FREEOS_OUT / f"FreeOS-H700-{m}.img"
            sys_img = prepare_gammaos_system(src_img, args.gammaos_img)
            build_image(src_img, OUT_DIR / f"GammaOS-H700-{m}_exp.img", sys_img)


if __name__ == "__main__":
    main()
