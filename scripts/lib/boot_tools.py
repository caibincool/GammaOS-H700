"""Android boot image v2, SVR4 newc CPIO, and Allwinner eGON checksum helpers."""
from __future__ import annotations

from collections.abc import Iterable
import hashlib
import struct


def align4(n: int) -> int:
    return (n + 3) & ~3


def align_page(n: int, psize: int = 2048) -> int:
    return ((n + psize - 1) // psize) * psize


def recompute_egon_checksum(raw_boot0: bytes) -> bytes:
    """Recompute Allwinner eGON.BT0 additive checksum (seed 0x5F0A6C39)."""
    buf = bytearray(raw_boot0)
    length = struct.unpack_from("<I", buf, 0x10)[0]
    struct.pack_into("<I", buf, 0x0C, 0x5F0A6C39)
    total = sum(struct.unpack_from(f"<{length // 4}I", buf, 0)) & 0xFFFFFFFF
    struct.pack_into("<I", buf, 0x0C, total)
    return bytes(buf)


def verify_egon_checksum(raw_boot0: bytes) -> bool:
    return recompute_egon_checksum(raw_boot0) == raw_boot0


def unpack_cpio_newc(raw: bytes) -> list[tuple[str, tuple[int, ...], bytes]]:
    """Parse SVR4 newc (070701) CPIO archive into (name, fields, data) list."""
    pos = 0
    entries: list[tuple[str, tuple[int, ...], bytes]] = []
    while pos + 110 <= len(raw):
        magic = raw[pos : pos + 6]
        if magic != b"070701":
            raise ValueError(f"Invalid CPIO magic at 0x{pos:x}: {magic!r}")
        hdr_hex = raw[pos + 6 : pos + 110].decode("ascii")
        vals = tuple(int(hdr_hex[i * 8 : (i + 1) * 8], 16) for i in range(13))
        filesize = vals[6]
        namesize = vals[11]
        nstart = pos + 110
        name = raw[nstart : nstart + namesize - 1].decode("utf-8", "surrogateescape")
        dstart = align4(nstart + namesize)
        dend = align4(dstart + filesize)
        data = raw[dstart : dstart + filesize]
        if name == "TRAILER!!!":
            break
        entries.append((name, vals, data))
        pos = dend
    return entries


def pack_cpio_newc(entries: Iterable[tuple[str, tuple[int, ...], bytes]]) -> bytes:
    """Serialize entries to 070701 CPIO archive padded cleanly to 512 bytes."""
    out = bytearray()
    for name, vals, data in entries:
        ino, mode, uid, gid, nlink, mtime, _, devmaj, devmin, rdevmaj, rdevmin, _, check = vals
        name_b = name.encode("utf-8", "surrogateescape") + b"\x00"
        hdr = (
            f"070701{ino:08x}{mode:08x}{uid:08x}{gid:08x}{nlink:08x}{mtime:08x}"
            f"{len(data):08x}{devmaj:08x}{devmin:08x}{rdevmaj:08x}{rdevmin:08x}"
            f"{len(name_b):08x}{check:08x}"
        ).encode("ascii")
        out.extend(hdr)
        out.extend(name_b)
        while len(out) % 4:
            out.append(0)
        out.extend(data)
        while len(out) % 4:
            out.append(0)

    trailer_name = b"TRAILER!!!\x00"
    trailer_hdr = (
        f"070701{'0' * 8}{'0' * 8}{'0' * 8}{'0' * 8}{'00000001'}{'0' * 8}"
        f"{'0' * 8}{'0' * 8}{'0' * 8}{'0' * 8}{'0' * 8}"
        f"{len(trailer_name):08x}{'0' * 8}"
    ).encode("ascii")
    out.extend(trailer_hdr)
    out.extend(trailer_name)
    while len(out) % 512:
        out.append(0)
    return bytes(out)


def parse_boot_v2(raw_boot: bytes) -> dict:
    """Parse Android v2 boot image header and payload slices."""
    magic, ksize, kaddr, rsize, raddr, ssize, saddr, taddr, psize, hvers, osver = struct.unpack_from(
        "<8s10I", raw_boot, 0
    )
    if magic != b"ANDROID!" or hvers != 2 or psize != 2048:
        raise ValueError(f"Unsupported boot image: magic={magic!r} hvers={hvers} psize={psize}")
    rec_sz, rec_off, hdr_sz, dtb_sz, dtb_addr = struct.unpack_from("<IQIIQ", raw_boot, 1632)
    if hdr_sz != 1660 or ssize != 0 or rec_sz != 0 or dtb_sz == 0:
        raise ValueError(
            f"Unexpected v2 geometry: hdr_sz={hdr_sz} ssize={ssize} rec_sz={rec_sz} dtb_sz={dtb_sz}"
        )
    k_off = psize
    r_off = k_off + align_page(ksize, psize)
    d_off = r_off + align_page(rsize, psize)
    dtb = raw_boot[d_off : d_off + dtb_sz]
    if dtb[:4] != b"\xd0\x0d\xfe\xed":
        raise ValueError(f"DTB missing FDT magic at 0x{d_off:x}: {dtb[:4].hex()}")
    return {
        "total_size": len(raw_boot),
        "psize": psize,
        "osver": osver,
        "kaddr": kaddr,
        "raddr": raddr,
        "saddr": saddr,
        "taddr": taddr,
        "dtb_addr": dtb_addr,
        "name": raw_boot[48:64],
        "cmdline": raw_boot[64:576].split(b"\x00", 1)[0].decode("ascii"),
        "kernel": raw_boot[k_off : k_off + ksize],
        "ramdisk_gz": raw_boot[r_off : r_off + rsize],
        "dtb": dtb,
    }


def rebuild_boot_v2(parsed: dict, new_cmdline: str, new_ramdisk_gz: bytes) -> bytes:
    """Serialize Android v2 boot image with updated cmdline, ramdisk, and SHA-1 ID."""
    psize = parsed["psize"]
    total = parsed["total_size"]
    kernel = parsed["kernel"]
    dtb = parsed["dtb"]

    cmd_b = new_cmdline.encode("ascii")
    if len(cmd_b) >= 512:
        raise ValueError(f"Cmdline too long: {len(cmd_b)}")

    kpages = align_page(len(kernel), psize) // psize
    rpages = align_page(len(new_ramdisk_gz), psize) // psize
    dpages = align_page(len(dtb), psize) // psize
    need = (1 + kpages + rpages + dpages) * psize
    if need > total:
        raise ValueError(f"Repacked boot image {need} exceeds partition size {total}")

    sha1 = hashlib.sha1()
    for part in (kernel, new_ramdisk_gz, b"", dtb):
        sha1.update(part)
        sha1.update(struct.pack("<I", len(part)))
    id_bytes = sha1.digest() + b"\x00" * 12

    out = bytearray(total)
    struct.pack_into(
        "<8s10I",
        out,
        0,
        b"ANDROID!",
        len(kernel),
        parsed["kaddr"],
        len(new_ramdisk_gz),
        parsed["raddr"],
        0,
        parsed["saddr"],
        parsed["taddr"],
        psize,
        2,
        parsed["osver"],
    )
    out[48:64] = parsed["name"]
    out[64 : 64 + len(cmd_b)] = cmd_b
    out[576:608] = id_bytes
    struct.pack_into("<IQIIQ", out, 1632, 0, 0, 1660, len(dtb), parsed["dtb_addr"])

    k_off = psize
    r_off = k_off + kpages * psize
    d_off = r_off + rpages * psize
    out[k_off : k_off + len(kernel)] = kernel
    out[r_off : r_off + len(new_ramdisk_gz)] = new_ramdisk_gz
    out[d_off : d_off + len(dtb)] = dtb
    return bytes(out)
