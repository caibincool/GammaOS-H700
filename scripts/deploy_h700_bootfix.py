"""核对设备与 boot 哈希后，备份并仅修复 TF 卡 boot 分区。"""
import argparse
import datetime
import hashlib
import json
import os
import struct
import subprocess
import sys
import traceback
import zlib
from pathlib import Path

from lib.ext4_reader import Ext4


def reader_class():
    return Ext4

BOOT_OFFSET, BOOT_SIZE = 0x9400000, 0x4000000
OLD_SHA = "5a8a151fc5b755455e3bf2d364144b0061d15b853c41d50de63ffb15d55f8d4a"
NEW_SHA = "978a44f8ec51794a047668b67712fcf43adbcf4d45f87492f4a9664fb0c9cb30"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read_at(f, offset, size):
    f.seek(offset)
    data = f.read(size)
    assert len(data) == size, "读取长度不足"
    return data


def check_disk(number, expected_size):
    cmd = f"Get-Disk -Number {number} | Select-Object Number,FriendlyName,SerialNumber,Size,IsReadOnly | ConvertTo-Json -Compress"
    result = subprocess.run(["powershell.exe", "-NoProfile", "-Command", cmd], capture_output=True, check=True)
    disk = json.loads(result.stdout)
    assert disk["Number"] == number
    assert disk["FriendlyName"] == "Generic- SD/MMC/MS PRO", disk
    assert disk["SerialNumber"].strip() == "2012062914345300", disk
    assert disk["Size"] == expected_size, disk
    assert not disk["IsReadOnly"], disk
    return disk


def check_gpt(f):
    def one(lba):
        header = bytearray(read_at(f, lba * 512, 512))
        assert header[:8] == b"EFI PART"
        size, checksum = struct.unpack_from("<II", header, 12)
        assert 92 <= size <= 512
        struct.pack_into("<I", header, 16, 0)
        assert zlib.crc32(header[:size]) & 0xffffffff == checksum
        start, count, width, crc = struct.unpack_from("<QIII", header, 72)
        assert count * width <= 0x100000
        entries = read_at(f, start * 512, count * width)
        assert zlib.crc32(entries) & 0xffffffff == crc
        return struct.unpack_from("<Q", header, 32)[0], entries, width
    backup, entries, width = one(1)
    assert one(backup)[0] == 1
    # 必须核对实际 GPT 中的 boot 区域，避免仅凭固定偏移写卡。
    parts = []
    for pos in range(0, len(entries), width):
        entry = entries[pos:pos + width]
        if entry[:16] == b"\0" * 16:
            continue
        first, last = struct.unpack_from("<QQ", entry, 32)
        name = entry[56:128].decode("utf-16le").rstrip("\0")
        parts.append({"name": name, "offset": first * 512, "size": (last - first + 1) * 512})
    assert any(p["name"] == "boot" and p["offset"] == BOOT_OFFSET and p["size"] == BOOT_SIZE for p in parts), parts
    return {"backup_lba": backup, "partitions": parts, "entries_sha256": sha(entries)}


def collect_logs(f, folder):
    rd = reader_class()(f, 0x28D400000)
    logs = []
    for parent in ["/free-persist", "/free-persist/h700-initial-setup", "/local/tmp", "/tombstones", "/system/dropbox"]:
        inode = rd.lookup(parent)
        if not inode:
            continue
        items = [(rd.inode_info(i)[1], name, i) for name, i, kind in rd.list_dir(inode) if kind == 1]
        for _, name, i in sorted(items, reverse=True)[:20]:
            size = rd.inode_info(i)[0]
            if size == 0:
                continue
            host = folder / (parent.strip("/").replace("/", "_") + "_" + name.replace(":", "_"))
            data = rd.read_file(i, 4 * 1024 * 1024)
            host.write_bytes(data)
            logs.append({"path": parent + "/" + name, "size": size, "saved": str(host)})
    return logs


def run(args, folder, result):
    device = rf"\\.\PhysicalDrive{args.disk}"
    result["disk"] = check_disk(args.disk, args.expected_size)
    result["device"] = device
    with open(device, "rb", buffering=0) as f:
        result["gpt"] = check_gpt(f)
        before = read_at(f, BOOT_OFFSET, BOOT_SIZE)
        result["boot_before_sha256"] = sha(before)
        (folder / "boot.before.bin").write_bytes(before)
        result["logs"] = collect_logs(f, folder)
        system = reader_class()(f, 0xD400000)
        inode = system.lookup("/system/build.prop")
        assert inode
        props = system.read_file(inode)
        (folder / "system-build.prop").write_bytes(props)
        assert b"GammaOS_Core_Beta3" in props, "卡上不是预期 GammaOS 系统"
        if args.vendor_manifest_sha256:
            vendor = reader_class()(f, 0x20D400000)
            inode = vendor.lookup("/etc/vintf/manifest.xml")
            assert inode
            result["vendor_manifest_sha256"] = sha(vendor.read_file(inode))
            assert result["vendor_manifest_sha256"] == args.vendor_manifest_sha256, "vendor 清单与补丁底座不符"
        # 保存临近分区边界，写后确认没有越界。
        guards = [(BOOT_OFFSET - 4096, read_at(f, BOOT_OFFSET - 4096, 4096)),
                  (BOOT_OFFSET + BOOT_SIZE, read_at(f, BOOT_OFFSET + BOOT_SIZE, 4096))]
    payload = args.boot_payload or ROOT / "repair-work/android13-dev-selinux/boot.after.bin"
    after = payload.read_bytes()
    target_sha = sha(after)
    assert len(after) == BOOT_SIZE
    if not args.boot_payload:
        assert target_sha == NEW_SHA
    if sha(before) == target_sha:
        result["status"] = "already_patched"
        return
    assert sha(before) == args.expected_boot_sha256, "卡上 boot 与预期版本不同，已备份及取日志，停止写入"
    if not args.apply:
        result["status"] = "inspected_no_write"
        return
    result["payload"] = str(payload)
    result["target_sha256"] = target_sha
    # 设备身份和全部前置条件通过后，才允许进入写模式。
    assert check_disk(args.disk, args.expected_size) == result["disk"]
    result["status"] = "prepared"
    (folder / "manifest.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    with open(device, "r+b", buffering=0) as f:
        assert read_at(f, BOOT_OFFSET, BOOT_SIZE) == before
        f.seek(BOOT_OFFSET)
        assert f.write(after) == len(after)
        f.flush()
        os.fsync(f.fileno())
        assert read_at(f, BOOT_OFFSET, BOOT_SIZE) == after
        assert check_gpt(f) == result["gpt"]
        for offset, data in guards:
            assert read_at(f, offset, len(data)) == data
    result["boot_after_sha256"] = target_sha
    result["status"] = "written_and_readback_verified"
    result["hardware_boot_test"] = "pending"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--disk", type=int, required=True)
    parser.add_argument("--expected-size", type=int, required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--boot-payload", type=Path)
    parser.add_argument("--expected-boot-sha256", default=OLD_SHA)
    parser.add_argument("--vendor-manifest-sha256")
    args = parser.parse_args()
    folder = ROOT / "repair-work" / ("tf-bootfix-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    folder.mkdir(parents=True)
    result = {"status": "started", "folder": str(folder)}
    try:
        run(args, folder, result)
    except Exception:
        result["status"] = "failed"
        result["error"] = traceback.format_exc()
    finally:
        data = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
        (folder / "manifest.json").write_text(data, encoding="utf-8")
        (ROOT / "repair-work/tf-bootfix-result.json").write_text(data, encoding="utf-8")
