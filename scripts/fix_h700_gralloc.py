"""恢复 FreeOS 已验证的 H700 图形分配器和显示属性。"""
import gzip
import hashlib
import json
from pathlib import Path
from fix_h700_android13_boot import components, patch_boot
from prepare_h700_init_diagnostic import unpack

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "repair-work/android13-h700-gralloc"
ANCHOR = b'chmod 0644 /android-root/second_stage_resources/system/etc/ramdisk/build.prop\n'
ADDITION = '''# FreeOS 的图形硬件属性原在 system/build.prop，移植时必须保留。
# 通用 gralloc.default 不能替代 H700 的 Mali 图形缓冲分配器。
printf '%s\\n' 'ro.hardware.gralloc=freeh700' 'ro.sf.lcd_density=213' 'debug.sf.disable_backpressure=1' >> /android-root/second_stage_resources/system/etc/ramdisk/build.prop
'''.encode("utf-8")


def transform(ramdisk):
    out, changed = bytearray(), 0
    for h, name, data in unpack(ramdisk):
        if name == b"init\0":
            assert data.count(ANCHOR) == 1 and ADDITION not in data
            data = data.replace(ANCHOR, ANCHOR + ADDITION, 1)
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
    before = (ROOT / "repair-work/android13-property-handoff/boot.after.bin").read_bytes()
    after = patch_boot(before, transform=transform)
    a, b = components(before)[1], components(after)[1]
    assert a[0] == b[0] and a[2:] == b[2:] and before[64:576] == after[64:576]
    old, new = unpack(a[1]), unpack(b[1])
    assert len(old) == len(new)
    assert [n for (_, n, d), (_, n2, d2) in zip(old, new) if n != n2 or d != d2] == [b"init\0"]
    init = next(d for _, n, d in new if n == b"init\0")
    assert init.index(ADDITION) < init.index(b"switch_root /android-root /init selinux_setup")
    (FOLDER / "init.after.sh").write_bytes(init)
    (FOLDER / "boot.before.bin").write_bytes(before)
    (FOLDER / "boot.after.bin").write_bytes(after)
    result = {"before_sha256": hashlib.sha256(before).hexdigest(), "after_sha256": hashlib.sha256(after).hexdigest(), "changed_cpio_entry": "init", "properties": {"ro.hardware.gralloc": "freeh700", "ro.sf.lcd_density": "213", "debug.sf.disable_backpressure": "1"}, "renderengine_backend_changed": False, "hardware_boot_test": "pending"}
    (FOLDER / "manifest.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
