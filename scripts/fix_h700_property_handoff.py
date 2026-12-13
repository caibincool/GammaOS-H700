"""补齐 Android 13 first-stage 向 second-stage 传递启动属性的约定。"""
import gzip
import hashlib
import json
from pathlib import Path
from fix_h700_android13_boot import components, patch_boot
from prepare_h700_init_diagnostic import unpack

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "repair-work/android13-property-handoff"
ANCHOR = (
    b'mount -t tmpfs -o mode=0755 tmpfs /android-root/debug_ramdisk ||\n'
    b"    fail 'unable to mount debug ramdisk'"
)
ADDITION = '''

# Android 13 只从 second_stage_resources 接收 ramdisk 启动属性。
# 直接跳过 first-stage 时，必须手工完成这次交接。
mount -t tmpfs -o mode=0755,nosuid,nodev,noexec tmpfs /android-root/second_stage_resources ||
    fail 'unable to mount second stage resources'
mkdir -p /android-root/second_stage_resources/system/etc/ramdisk
cp /android-root/default.prop /android-root/second_stage_resources/system/etc/ramdisk/build.prop ||
    fail 'unable to hand off H700 boot properties'
chmod 0644 /android-root/second_stage_resources/system/etc/ramdisk/build.prop
echo '[gamma-handoff] Android 13 ramdisk properties prepared' >> "$LOG"
'''.encode("utf-8")


def transform(ramdisk):
    entries, out, changed = unpack(ramdisk), bytearray(), 0
    for h, name, data in entries:
        if name == b"init\0":
            assert data.count(ANCHOR) == 1
            assert ADDITION not in data
            data = data.replace(ANCHOR, ANCHOR + ADDITION, 1)
            # 上轮实际日志证明 timeout applet 不可用，改为一次性内核环形缓冲快照。
            old = (
                '# 内核输出独立采集，上限 4MiB，最多持续 180 秒。\n'
                '/bin/busybox timeout 180 /bin/busybox head -c 4194304 /proc/kmsg >"$DIAG/GAMMA_KERNEL.log" 2>&1 &'
            ).encode("utf-8")
            new = (
                '# 保存切换到 Android 前的内核环形缓冲快照，不启动额外驻留进程。\n'
                '/bin/busybox dmesg >"$DIAG/GAMMA_KERNEL.log" 2>&1 || true'
            ).encode("utf-8")
            if old in data:
                data = data.replace(old, new, 1)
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
    FOLDER.mkdir(parents=True, exist_ok=True)
    before = (ROOT / "repair-work/android13-init-diagnostic/boot.after.bin").read_bytes()
    after = patch_boot(before, transform=transform)
    a, b = components(before)[1], components(after)[1]
    assert a[0] == b[0] and a[2:] == b[2:] and before[64:576] == after[64:576]
    old, new = unpack(a[1]), unpack(b[1])
    assert len(old) == len(new)
    assert [name for (_, name, d), (_, name2, d2) in zip(old, new) if name != name2 or d != d2] == [b"init\0"]
    init = next(d for _, name, d in new if name == b"init\0")
    assert init.index(ADDITION) < init.index(b"switch_root /android-root /init selinux_setup")
    (FOLDER / "init.after.sh").write_bytes(init)
    (FOLDER / "boot.before.bin").write_bytes(before)
    (FOLDER / "boot.after.bin").write_bytes(after)
    result = {"before_sha256": hashlib.sha256(before).hexdigest(), "after_sha256": hashlib.sha256(after).hexdigest(), "changed_cpio_entry": "init", "fix": "Android 13 second-stage ramdisk property handoff", "hardware_boot_test": "pending"}
    (FOLDER / "manifest.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
