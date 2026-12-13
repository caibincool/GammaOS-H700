"""恢复 H700 按键、调整 TV 初始界面缩放，并屏蔽无 HAL 的蓝牙声明。"""
import gzip
import hashlib
import json
from pathlib import Path
from fix_h700_android13_boot import components, patch_boot
from prepare_h700_init_diagnostic import unpack

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "repair-work/android13-controls-display"
ASSETS = Path(__file__).resolve().parent / "assets"
PAYLOADS = {
    b"grow/h700-ANBERNIC.kl\0": ASSETS / "h700-ANBERNIC.kl",
    b"grow/h700-bluetooth-unavailable.xml\0": ASSETS / "h700-bluetooth-unavailable.xml",
}
ANCHOR = b"echo '[gamma-handoff] thermal 1.0 and 2.0 declared' >> \"$LOG\"\n"
ADDITION = '''# 保留系统通用按键表，只补充 H700 专用表，覆盖目录存放于 tmpfs。
mkdir -p /android-root/metadata/gamma-keylayout
cp -a /android-root/system/usr/keylayout/. /android-root/metadata/gamma-keylayout/ ||
    fail 'unable to copy Android key layouts'
for name in ANBERNIC-keys Vendor_0001_Product_0001 Vendor_0001_Product_0001_Version_0100; do
    cp /grow/h700-ANBERNIC.kl "/android-root/metadata/gamma-keylayout/$name.kl" ||
        fail 'unable to prepare H700 key layout'
    chmod 0644 "/android-root/metadata/gamma-keylayout/$name.kl"
done
mount -o bind /android-root/metadata/gamma-keylayout /android-root/system/usr/keylayout ||
    fail 'unable to bind H700 key layouts'
# 缺少 HCI HAL 时取消蓝牙能力声明，保留其余硬件能力，不卸载蓝牙应用。
mkdir -p /android-root/metadata/gamma-vendor-permissions
cp -a /android-root/vendor/etc/permissions/. /android-root/metadata/gamma-vendor-permissions/ ||
    fail 'unable to copy vendor hardware permissions'
cp /grow/h700-bluetooth-unavailable.xml /android-root/metadata/gamma-vendor-permissions/h700-bluetooth-unavailable.xml
chmod 0644 /android-root/metadata/gamma-vendor-permissions/h700-bluetooth-unavailable.xml
mount -o bind /android-root/metadata/gamma-vendor-permissions /android-root/vendor/etc/permissions ||
    fail 'unable to bind H700 hardware permissions'
echo '[gamma-handoff] H700 key layouts, TV density 120, Bluetooth unavailable' >> "$LOG"
'''.encode("utf-8")


def transform(ramdisk):
    entries, out, changed = unpack(ramdisk), bytearray(), 0
    assert not any(n in PAYLOADS for _, n, _ in entries)
    ino = max(int(h[6:14], 16) for h, _, _ in entries) + 1
    template = next(h for h, n, _ in entries if n == b"grow/h700-vintf-manifest.xml\0")
    for index, (name, path) in enumerate(PAYLOADS.items()):
        payload, h = path.read_bytes(), bytearray(template)
        h[6:14] = f"{ino + index:08x}".encode("ascii")
        h[54:62] = f"{len(payload):08x}".encode("ascii")
        h[94:102] = f"{len(name):08x}".encode("ascii")
        entries.insert(-1, (h, name, payload))
    for h, name, data in entries:
        if name == b"init\0":
            assert data.count(ANCHOR) == 1 and ADDITION not in data
            assert data.count(b"ro.sf.lcd_density=213") == 1
            data = data.replace(b"ro.sf.lcd_density=213", b"ro.sf.lcd_density=120", 1)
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
    before = (ROOT / "repair-work/android13-thermal-manifest/boot.after.bin").read_bytes()
    after = patch_boot(before, transform=transform)
    a, b = components(before)[1], components(after)[1]
    assert a[0] == b[0] and a[2:] == b[2:] and before[64:576] == after[64:576]
    old = {n: (h, d) for h, n, d in unpack(a[1])}
    new = {n: (h, d) for h, n, d in unpack(b[1])}
    assert new.keys() - old.keys() == set(PAYLOADS)
    assert [n for n in old if old[n] != new[n]] == [b"init\0"]
    for n, path in PAYLOADS.items():
        assert new[n][1] == path.read_bytes()
        assert int(new[n][0][14:22], 16) == 0o100644
    init = new[b"init\0"][1]
    assert init.index(ADDITION) < init.index(b"switch_root /android-root /init selinux_setup")
    assert b"ANDROID_FILE__dev_kmsg" not in init
    (FOLDER / "init.after.sh").write_bytes(init)
    (FOLDER / "boot.before.bin").write_bytes(before)
    (FOLDER / "boot.after.bin").write_bytes(after)
    result = {"before_sha256": hashlib.sha256(before).hexdigest(), "after_sha256": hashlib.sha256(after).hexdigest(), "changed_cpio_entry": "init", "added_cpio_entries": [n[:-1].decode() for n in PAYLOADS], "density": 120, "physical_resolution_changed": False, "bluetooth": "unavailable_until_HCI_HAL_is_ported", "hardware_test": "pending"}
    (FOLDER / "manifest.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
