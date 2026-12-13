"""Automatic GPT + ext4 userdata shrinking for H700 GammaOS images."""
from __future__ import annotations

import os
import struct
import subprocess
import zlib
from pathlib import Path

from fix_h700_boot_and_su_stub import E2FSCK, CYG_BIN, dump_sparse_slice, run_tool, to_cyg

RESIZE2FS = str(Path(E2FSCK).with_name("resize2fs.exe"))
SECTOR = 512
ALIGN_4MIB = 4 * 1024 * 1024


def _read_gpt_table(f) -> tuple[bytearray, bytearray, int, int, int]:
    f.seek(SECTOR)
    hdr = bytearray(f.read(SECTOR))
    assert hdr[:8] == b"EFI PART", "Invalid primary GPT header"
    hdr_size, hdr_crc = struct.unpack_from("<II", hdr, 12)
    assert 92 <= hdr_size <= SECTOR
    part_lba, num_parts, entry_size, entries_crc = struct.unpack_from("<QIII", hdr, 72)
    f.seek(part_lba * SECTOR)
    entries = bytearray(f.read(num_parts * entry_size))
    assert (zlib.crc32(entries) & 0xFFFFFFFF) == entries_crc, "Primary GPT entries CRC mismatch"
    return hdr, entries, hdr_size, part_lba, entry_size


def _ext4_used_bytes(img: Path, part_off: int) -> tuple[int, int]:
    with img.open("rb") as f:
        f.seek(part_off + 1024)
        sb = f.read(64)
    b_cnt, _r_cnt, f_cnt = struct.unpack("<III", sb[4:16])
    return (b_cnt - f_cnt) * 4096, b_cnt * 4096


def shrink_userdata_image(
    img: Path,
    work_dir: Path,
    *,
    headroom_mb: int = 3072,
    min_userdata_mb: int = 7168,
    min_savings_mb: int = 512,
) -> tuple[bool, int, int]:
    """Shrink trailing userdata ext4 + GPT on an H700 image when free space exceeds headroom.

    Returns (shrunk, old_image_bytes, new_image_bytes).
    """
    old_img_size = img.stat().st_size
    with img.open("rb") as f:
        hdr, entries, hdr_size, part_lba, entry_size = _read_gpt_table(f)
        last_idx = -1
        last_first = 0
        last_last = 0
        last_name = ""
        for idx in range(len(entries) // entry_size):
            ent = entries[idx * entry_size:(idx + 1) * entry_size]
            if ent[:16] == b"\x00" * 16:
                continue
            first, last = struct.unpack_from("<QQ", ent, 32)
            name = ent[56:128].decode("utf-16le").rstrip("\x00")
            if last > last_last:
                last_idx = idx
                last_first = first
                last_last = last
                last_name = name

    assert last_idx >= 0 and last_name == "userdata", f"Expected trailing userdata partition, got {last_name!r}"
    ud_off = last_first * SECTOR
    old_ud_size = (last_last - last_first + 1) * SECTOR
    used_bytes, _ = _ext4_used_bytes(img, ud_off)

    raw_target = max(used_bytes + headroom_mb * 1024 * 1024, min_userdata_mb * 1024 * 1024)
    target_ud_size = ((raw_target + ALIGN_4MIB - 1) // ALIGN_4MIB) * ALIGN_4MIB
    if old_ud_size - target_ud_size < min_savings_mb * 1024 * 1024:
        return False, old_img_size, old_img_size

    target_blocks_4k = target_ud_size // 4096
    ud_work = work_dir / f"{img.name}.shrink_userdata.ext4"
    dump_sparse_slice(img, ud_off, old_ud_size, ud_work)
    try:
        run_tool([E2FSCK, "-f", "-y", to_cyg(ud_work)])
        env = os.environ.copy()
        env["PATH"] = f"{CYG_BIN};{env.get('PATH', '')}"
        min_res = subprocess.run([RESIZE2FS, "-P", to_cyg(ud_work)], capture_output=True, text=True, check=True, env=env)
        for line in ((min_res.stdout or "") + "\n" + (min_res.stderr or "")).splitlines():
            if ":" in line:
                tail = line.split(":")[-1].strip()
                if tail.isdigit():
                    min_blocks_4k = int(tail)
                    min_aligned = ((min_blocks_4k * 4096 + ALIGN_4MIB - 1) // ALIGN_4MIB) * ALIGN_4MIB
                    if min_aligned > target_ud_size:
                        target_ud_size = min_aligned
                        target_blocks_4k = target_ud_size // 4096
        if old_ud_size - target_ud_size < min_savings_mb * 1024 * 1024:
            return False, old_img_size, old_img_size
        run_tool([RESIZE2FS, to_cyg(ud_work), str(target_blocks_4k)])
        run_tool([E2FSCK, "-f", "-n", to_cyg(ud_work)])

        new_last_lba = last_first + (target_ud_size // SECTOR) - 1
        # 33 sectors after last usable LBA: 32 sectors backup entries + 1 sector backup header.
        backup_entries_lba = new_last_lba + 1
        backup_hdr_lba = new_last_lba + 33
        new_img_size = (backup_hdr_lba + 1) * SECTOR

        struct.pack_into("<Q", entries, last_idx * entry_size + 40, new_last_lba)
        entries_crc = zlib.crc32(entries) & 0xFFFFFFFF

        # Update primary GPT header
        struct.pack_into("<Q", hdr, 32, backup_hdr_lba)   # AlternateLBA
        struct.pack_into("<Q", hdr, 48, new_last_lba)     # LastUsableLBA
        struct.pack_into("<I", hdr, 88, entries_crc)      # PartitionEntryArrayCRC32
        struct.pack_into("<I", hdr, 16, 0)
        struct.pack_into("<I", hdr, 16, zlib.crc32(hdr[:hdr_size]) & 0xFFFFFFFF)

        # Build backup GPT header
        bak_hdr = bytearray(hdr)
        struct.pack_into("<Q", bak_hdr, 24, backup_hdr_lba)      # MyLBA
        struct.pack_into("<Q", bak_hdr, 32, 1)                   # AlternateLBA
        struct.pack_into("<Q", bak_hdr, 72, backup_entries_lba)  # PartitionEntryLBA
        struct.pack_into("<I", bak_hdr, 16, 0)
        struct.pack_into("<I", bak_hdr, 16, zlib.crc32(bak_hdr[:hdr_size]) & 0xFFFFFFFF)

        chunk = 8 * 1024 * 1024
        with img.open("r+b") as out_f, ud_work.open("rb") as src_f:
            out_f.seek(ud_off)
            written = 0
            while written < target_ud_size:
                buf = src_f.read(min(chunk, target_ud_size - written))
                if not buf:
                    break
                out_f.write(buf)
                written += len(buf)
            assert written == target_ud_size, f"Short write: {written} != {target_ud_size}"

            out_f.seek(SECTOR)
            out_f.write(hdr)
            out_f.seek(part_lba * SECTOR)
            out_f.write(entries)

            # Keep Protective MBR (LBA 0) size_in_lba consistent with the shrunk GPT.
            out_f.seek(446)
            mbr_p0 = bytearray(out_f.read(16))
            if mbr_p0[4] == 0xEE:
                struct.pack_into("<I", mbr_p0, 12, min(0xFFFFFFFF, (new_img_size // SECTOR) - 1))
                out_f.seek(446)
                out_f.write(mbr_p0)

            out_f.seek(backup_entries_lba * SECTOR)
            out_f.write(entries)
            out_f.seek(backup_hdr_lba * SECTOR)
            out_f.write(bak_hdr)
            out_f.truncate(new_img_size)
    finally:
        if ud_work.exists():
            ud_work.unlink()

    return True, old_img_size, new_img_size
