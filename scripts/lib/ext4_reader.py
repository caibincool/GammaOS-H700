"""Read-only EXT4 filesystem parser for Android/GammaOS disk images."""
from __future__ import annotations

import struct


def read_at(f, pos: int, size: int) -> bytes:
    """Read sector-aligned slice from a binary stream (supports raw block devices & files)."""
    start = (pos // 512) * 512
    end = ((pos + size + 511) // 512) * 512
    f.seek(start)
    buf = f.read(end - start)
    off = pos - start
    return buf[off : off + size]


class Ext4:
    """Minimal read-only EXT4 extent/directory/inode reader."""

    def __init__(self, f, part_off: int):
        self.f = f
        self.off = part_off
        sb = read_at(f, part_off + 1024, 1024)
        self.bsz = 1024 << struct.unpack_from("<I", sb, 0x18)[0]
        self.inodes_per_grp = struct.unpack_from("<I", sb, 0x28)[0]
        self.inode_size = struct.unpack_from("<H", sb, 0x58)[0]
        self.desc_size = (
            struct.unpack_from("<H", sb, 0xFE)[0]
            if (struct.unpack_from("<I", sb, 0x60)[0] & 0x80)
            else 32
        )
        self.bg = read_at(
            f, part_off + (self.bsz if self.bsz > 1024 else 2048), self.desc_size * 512
        )

    def read_blk(self, b: int) -> bytes:
        return read_at(self.f, self.off + b * self.bsz, self.bsz)

    def read_inode(self, ino: int) -> bytes:
        g, idx = (ino - 1) // self.inodes_per_grp, (ino - 1) % self.inodes_per_grp
        go = g * self.desc_size
        it = struct.unpack_from("<I", self.bg, go + 8)[0]
        if self.desc_size >= 64:
            it |= struct.unpack_from("<I", self.bg, go + 0x28)[0] << 32
        return read_at(
            self.f, self.off + it * self.bsz + idx * self.inode_size, self.inode_size
        )

    def _extents(self, node: bytes, out: list[tuple[int, int, int]]) -> None:
        magic, entries, _, depth = struct.unpack_from("<HHHH", node, 0)
        if magic != 0xF30A:
            return
        if depth == 0:
            for i in range(entries):
                ee_blk, ee_len, ee_hi, ee_lo = struct.unpack_from("<IHHI", node, 12 + i * 12)
                if ee_len > 0x8000:
                    continue
                out.append((ee_blk, ee_len, (ee_hi << 32) | ee_lo))
        else:
            for i in range(entries):
                _, ei_lo, ei_hi, _ = struct.unpack_from("<IIHH", node, 12 + i * 12)
                self._extents(self.read_blk((ei_hi << 32) | ei_lo), out)

    def inode_info(self, ino: int) -> tuple[int, int]:
        raw = self.read_inode(ino)
        sz = struct.unpack_from("<I", raw, 4)[0] | (
            struct.unpack_from("<I", raw, 0x6C)[0] << 32
        )
        mtime = struct.unpack_from("<I", raw, 0x10)[0]
        return sz, mtime

    def read_file(self, ino: int, max_bytes: int = 262144) -> bytes:
        raw = self.read_inode(ino)
        mode = struct.unpack_from("<H", raw, 0)[0]
        sz = struct.unpack_from("<I", raw, 4)[0] | (
            struct.unpack_from("<I", raw, 0x6C)[0] << 32
        )
        flags = struct.unpack_from("<I", raw, 0x20)[0]
        if (mode & 0xF000) == 0xA000 and sz <= 60 and not (flags & 0x80000):
            return raw[0x28 : 0x28 + sz]
        exts: list[tuple[int, int, int]] = []
        self._extents(raw[0x28:0x64], exts)
        take_sz = min(sz, max_bytes)
        buf = bytearray(take_sz)
        for lblk, cnt, pblk in exts:
            for j in range(cnt):
                pos = (lblk + j) * self.bsz
                if pos >= take_sz:
                    break
                b = self.read_blk(pblk + j)
                take = min(len(b), take_sz - pos)
                buf[pos : pos + take] = b[:take]
        return bytes(buf)

    def list_dir(self, ino: int) -> list[tuple[str, int, int]]:
        data = self.read_file(ino, max_bytes=1048576)
        pos = 0
        res: list[tuple[str, int, int]] = []
        while pos + 8 <= len(data):
            c_ino, rec_len, nlen, ftype = struct.unpack_from("<IHBB", data, pos)
            if rec_len == 0:
                break
            if c_ino and nlen:
                name = data[pos + 8 : pos + 8 + nlen].decode("utf-8", "replace")
                if name not in (".", ".."):
                    res.append((name, c_ino, ftype))
            pos += rec_len
        return res

    def lookup(self, path: str) -> int | None:
        cur = 2
        for part in [p for p in path.split("/") if p]:
            found = None
            for n, c, _ in self.list_dir(cur):
                if n == part:
                    found = c
                    break
            if found is None:
                return None
            cur = found
        return cur
