"""仅在 ramdisk 添加 Android init 接管前的持久日志，不改系统库。"""
import gzip
import hashlib
import json
from pathlib import Path
from fix_h700_android13_boot import components, patch_boot

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "repair-work/android13-init-diagnostic"
MARKER = b"exec /bin/busybox switch_root /android-root /init selinux_setup"
ADDITION = '''# 临时诊断：保留 init 接管前的错误及 Android 原生 KernelLogger 输出。
DIAG=/android-root/data/free-persist
mkdir -p "$DIAG"
for name in GAMMA_INIT GAMMA_EXEC GAMMA_KERNEL; do
    if [ -f "$DIAG/$name.log" ]; then
        mv "$DIAG/$name.log" "$DIAG/$name.previous.log"
    fi
done
exec 6>>"$DIAG/GAMMA_INIT.log"
chmod 0600 "$DIAG/GAMMA_INIT.log"
ANDROID_FILE__dev_kmsg=6
export ANDROID_FILE__dev_kmsg
echo '[gamma-diag] inherited KernelLogger fd=6 prepared' >&6
echo '[gamma-diag] /dev/selinux:' >&6
ls -ld /android-root/dev/selinux >&6 2>&1
echo '[gamma-diag] mount state:' >&6
cat /proc/mounts >&6
# 内核输出独立采集，上限 4MiB，最多持续 180 秒。
/bin/busybox timeout 180 /bin/busybox head -c 4194304 /proc/kmsg >"$DIAG/GAMMA_KERNEL.log" 2>&1 &
chmod 0600 "$DIAG/GAMMA_KERNEL.log" 2>/dev/null || true
exec </android-root/dev/null >>"$DIAG/GAMMA_EXEC.log" 2>&1
chmod 0600 "$DIAG/GAMMA_EXEC.log"
echo '[gamma-diag] executing Android init selinux_setup'
sync
'''.encode("utf-8")


def unpack(ramdisk):
    raw, pos, entries = gzip.decompress(ramdisk), 0, []
    while pos + 110 <= len(raw):
        h = bytearray(raw[pos:pos + 110])
        assert h[:6] == b"070701"
        size, n = int(h[54:62], 16), int(h[94:102], 16)
        name = raw[pos + 110:pos + 110 + n]
        d = (pos + 110 + n + 3) & ~3
        entries.append((h, name, raw[d:d + size]))
        pos = (d + size + 3) & ~3
        if name == b"TRAILER!!!\0":
            break
    return entries


def transform(ramdisk):
    entries, changed, out = unpack(ramdisk), 0, bytearray()
    for h, name, data in entries:
        if name == b"init\0":
            assert data.count(MARKER) == 1 and b"GAMMA_INIT" not in data
            data = data.replace(MARKER, ADDITION + MARKER, 1)
            (FOLDER / "init.diagnostic.sh").write_bytes(data)
            h[54:62] = f"{len(data):08x}".encode("ascii")
            changed += 1
        out.extend(h)
        out.extend(name)
        out.extend(b"\0" * (-len(out) % 4))
        out.extend(data)
        out.extend(b"\0" * (-len(out) % 4))
    assert changed == 1
    out.extend(b"\0" * (-len(out) % 512))
    return gzip.compress(bytes(out), compresslevel=6, mtime=0)


if __name__ == "__main__":
    # 此历史诊断会向 zygote 继承未允许的 FD，禁止再次生成可部署 boot。
    raise SystemExit("已停用：继承日志 FD 会阻断 system_server，请使用 prepare_h700_clean_boot.py")
    FOLDER.mkdir(parents=True, exist_ok=True)
    before = (ROOT / "repair-work/android13-dev-selinux/boot.after.bin").read_bytes()
    after = patch_boot(before, transform=transform)
    a, b = components(before)[1], components(after)[1]
    assert a[0] == b[0] and a[2:] == b[2:] and before[64:576] == after[64:576]
    old, new = unpack(a[1]), unpack(b[1])
    assert [n for (_, n, d), (_, n2, d2) in zip(old, new) if n != n2 or d != d2] == [b"init\0"]
    # 确认 ramdisk 的 BusyBox 提供诊断依赖的 applet。
    busybox = next(d for _, n, d in old if n == b"bin/busybox\0")
    for command in (b"timeout\0", b"head\0"):
        assert command in busybox, command
    (FOLDER / "boot.before.bin").write_bytes(before)
    (FOLDER / "boot.after.bin").write_bytes(after)
    result = {"before_sha256": hashlib.sha256(before).hexdigest(), "after_sha256": hashlib.sha256(after).hexdigest(), "changed_cpio_entry": "init", "temporary_diagnostic": True, "hardware_boot_test": "pending"}
    (FOLDER / "manifest.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
