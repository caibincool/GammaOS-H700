"""补齐 H700 shell ramdisk 跳过的 Android 13 first-stage 初始化。"""
import argparse
import gzip
import hashlib
import json
import shutil
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BOOT_OFFSET = 0x9400000
BOOT_SIZE = 0x4000000
HELPER = "grow/prepare-android-dev-bootfix1.sh"
ANCHOR = b'chmod 0755 "$root/dev" "$root/dev/pts" "$root/dev/socket" "$root/dev/block" "$root/dev/block/by-name"\n'
ADDITION = (
    '# Android 13 selinux_setup 强制检查此目录，必须补齐 first-stage 约定。\n'
    'mkdir -p "$root/dev/selinux"\n'
    'chmod 0744 "$root/dev/selinux"\n'
).encode("utf-8")


def patch_ramdisk(ramdisk):
    raw = gzip.decompress(ramdisk)
    pos, out, found = 0, bytearray(), False
    while pos + 110 <= len(raw):
        header = bytearray(raw[pos:pos + 110])
        assert header[:6] == b"070701", "CPIO 格式错误"
        size, namesize = int(header[54:62], 16), int(header[94:102], 16)
        name = raw[pos + 110:pos + 110 + namesize]
        start = (pos + 110 + namesize + 3) & ~3
        data = raw[start:start + size]
        pos = (start + size + 3) & ~3
        if name[:-1].decode("ascii") == HELPER:
            assert data.count(ANCHOR) == 1, "无法定位已验证的 FreeOS /dev 初始化"
            assert ADDITION not in data, "镜像已经包含此修复"
            data = data.replace(ANCHOR, ANCHOR + ADDITION, 1)
            header[54:62] = f"{len(data):08x}".encode("ascii")
            found = True
        out.extend(header)
        out.extend(name)
        out.extend(b"\0" * (-len(out) % 4))
        out.extend(data)
        out.extend(b"\0" * (-len(out) % 4))
        if name == b"TRAILER!!!\0":
            break
    assert found, "缺少 FreeOS /dev 初始化脚本"
    out.extend(b"\0" * (-len(out) % 512))
    return gzip.compress(bytes(out), compresslevel=6, mtime=0)


def components(boot):
    assert boot[:8] == b"ANDROID!"
    ksize, _, rsize, _, ssize, _, _, page, version = struct.unpack_from("<9I", boot, 8)
    assert page == 2048 and version == 2
    recovery_size = struct.unpack_from("<I", boot, 1632)[0]
    assert recovery_size == 0, "暂不支持带 recovery_dtbo 的镜像"
    dtbsize = struct.unpack_from("<I", boot, 1648)[0]
    pos, parts = page, []
    for size in (ksize, rsize, ssize, dtbsize):
        assert pos + size <= len(boot)
        parts.append(boot[pos:pos + size])
        pos += (size + page - 1) // page * page
    return page, parts


def patch_boot(boot, transform=patch_ramdisk):
    page, parts = components(boot)
    parts[1] = transform(parts[1])
    out = bytearray(len(boot))
    out[:page] = boot[:page]
    struct.pack_into("<I", out, 16, len(parts[1]))
    # Android v2 的摘要包括 v1 引入的 recovery_dtbo 长度，即使其长度为零。
    digest = hashlib.sha1()
    for part in (*parts[:3], b"", parts[3]):
        digest.update(part)
        digest.update(struct.pack("<I", len(part)))
    out[576:608] = digest.digest() + b"\0" * 12
    pos = page
    for part in parts:
        assert pos + len(part) <= len(out)
        out[pos:pos + len(part)] = part
        pos += (len(part) + page - 1) // page * page
    return bytes(out)


def verify_ramdisk(before, after):
    def unpack(data):
        raw, pos, entries = gzip.decompress(data), 0, {}
        while pos + 110 <= len(raw):
            header = raw[pos:pos + 110]
            size, namesize = int(header[54:62], 16), int(header[94:102], 16)
            name = raw[pos + 110:pos + 110 + namesize - 1].decode("ascii")
            start = (pos + 110 + namesize + 3) & ~3
            entries[name] = (header[:54] + header[62:], raw[start:start + size])
            pos = (start + size + 3) & ~3
            if name == "TRAILER!!!":
                break
        return entries
    a, b = unpack(before), unpack(after)
    assert a.keys() == b.keys()
    assert [key for key in a if a[key] != b[key]] == [HELPER]
    assert a[HELPER][0] == b[HELPER][0]
    assert b[HELPER][1] == a[HELPER][1].replace(ANCHOR, ANCHOR + ADDITION, 1)


def build(source, output):
    assert source.resolve() != output.resolve()
    assert not output.exists(), "不得覆盖已存在版本"
    partial = output.with_suffix(".img.partial")
    assert not partial.exists()
    folder = ROOT / "repair-work/android13-dev-selinux"
    folder.mkdir(parents=True, exist_ok=True)
    with source.open("rb") as f:
        f.seek(BOOT_OFFSET)
        before = f.read(BOOT_SIZE)
    after = patch_boot(before)
    a, b = components(before)[1], components(after)[1]
    assert a[0] == b[0] and a[2:] == b[2:]
    assert before[64:576] == after[64:576]
    verify_ramdisk(a[1], b[1])
    (folder / "boot.before.bin").write_bytes(before)
    (folder / "boot.after.bin").write_bytes(after)
    print("复制原镜像，保留原文件", flush=True)
    shutil.copyfile(source, partial)
    with partial.open("r+b") as f:
        f.seek(BOOT_OFFSET)
        assert f.write(after) == BOOT_SIZE
        f.flush()
    print("逐块验证：仅 boot 分区变化，并计算整镜像 SHA-256", flush=True)
    old_hash, new_hash = hashlib.sha256(), hashlib.sha256()
    with source.open("rb") as a, partial.open("rb") as b:
        pos = 0
        while True:
            x, y = a.read(16 * 1024 * 1024), b.read(16 * 1024 * 1024)
            assert len(x) == len(y)
            if not x:
                break
            old_hash.update(x)
            new_hash.update(y)
            lo, hi = max(pos, BOOT_OFFSET), min(pos + len(x), BOOT_OFFSET + BOOT_SIZE)
            if lo < hi:
                assert x[:lo - pos] == y[:lo - pos]
                assert x[hi - pos:] == y[hi - pos:]
                assert y[lo - pos:hi - pos] == after[lo - BOOT_OFFSET:hi - BOOT_OFFSET]
            else:
                assert x == y, f"非 boot 区域变化：{pos:#x}"
            pos += len(x)
    partial.replace(output)
    result = {
        "status": "built_and_byte_verified",
        "source": str(source.resolve()),
        "source_sha256": old_hash.hexdigest(),
        "output": str(output.resolve()),
        "size": output.stat().st_size,
        "sha256": new_hash.hexdigest(),
        "boot_before_sha256": hashlib.sha256(before).hexdigest(),
        "boot_after_sha256": hashlib.sha256(after).hexdigest(),
        "changed_cpio_entry": HELPER,
        "unchanged": ["kernel", "boot_dtb", "cmdline", "boot0", "toc1", "gpt", "system", "vendor", "userdata"],
        "hardware_boot_test": "pending",
    }
    output.with_suffix(".img.manifest.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    output.with_suffix(".img.sha256").write_text(new_hash.hexdigest() + "  " + output.name + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT / "output/GammaOS-H700-rg34xxsp-2GB-fixed-20261115_exp.img")
    parser.add_argument("--output", type=Path, default=ROOT / "output/GammaOS-H700-rg34xxsp-2GB-bootfix-20261116_exp.img")
    args = parser.parse_args()
    build(args.source, args.output)
