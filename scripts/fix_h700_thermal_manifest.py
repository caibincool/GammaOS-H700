"""补齐 thermal HIDL 继承接口，通过 boot 覆盖清单而不改写 vendor。"""
import gzip
import hashlib
import json
import xml.etree.ElementTree as ET
from pathlib import Path
from fix_h700_android13_boot import components, patch_boot
from prepare_h700_init_diagnostic import unpack

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "repair-work/android13-thermal-manifest"
ASSET = Path(__file__).resolve().parent / "assets/h700-vintf-manifest.xml"
ENTRY = b"grow/h700-vintf-manifest.xml\0"
ANCHOR = b"echo '[gamma-handoff] Android 13 ramdisk properties prepared' >> \"$LOG\"\n"
ADDITION = '''# HIDL 2.0 服务必须同时声明其 1.0 继承接口，否则 A13 拒绝注册。
# 将清单复制到已挂载 tmpfs 后绑定，不改写只读 vendor 文件系统。
cp /grow/h700-vintf-manifest.xml /android-root/metadata/h700-vintf-manifest.xml ||
    fail 'unable to prepare H700 thermal manifest'
chmod 0644 /android-root/metadata/h700-vintf-manifest.xml
mount -o bind /android-root/metadata/h700-vintf-manifest.xml /android-root/vendor/etc/vintf/manifest.xml ||
    fail 'unable to bind H700 thermal manifest'
echo '[gamma-handoff] thermal 1.0 and 2.0 declared' >> "$LOG"
'''.encode("utf-8")


def transform(ramdisk):
    payload = ASSET.read_bytes()
    assert hashlib.sha256(payload).hexdigest() == "6959fd7c9ee5f86ab5f7ab696f41713caa407c9f8c46a7bee066ca5db5d9fc86"
    tree = ET.fromstring(payload)
    thermal = next(h for h in tree.findall("hal") if h.findtext("name") == "android.hardware.thermal")
    assert {x.text for x in thermal.findall("version")} == {"1.0", "2.0"}
    assert {x.text for x in thermal.findall("fqname")} == {"@1.0::IThermal/default", "@2.0::IThermal/default"}
    entries, out, changed = unpack(ramdisk), bytearray(), 0
    assert not any(n == ENTRY for _, n, _ in entries)
    ino = max(int(h[6:14], 16) for h, _, _ in entries) + 1
    template = bytearray(next(h for h, n, _ in entries if n == b"init\0"))
    template[6:14] = f"{ino:08x}".encode("ascii")
    template[14:46] = b"000081a4000000000000000000000001"
    template[46:54] = b"00000000"
    template[54:62] = f"{len(payload):08x}".encode("ascii")
    template[94:102] = f"{len(ENTRY):08x}".encode("ascii")
    template[102:110] = b"00000000"
    entries.insert(-1, (template, ENTRY, payload))
    for h, name, data in entries:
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
    before = (ROOT / "repair-work/android13-clean-boot/boot.after.bin").read_bytes()
    after = patch_boot(before, transform=transform)
    a, b = components(before)[1], components(after)[1]
    assert a[0] == b[0] and a[2:] == b[2:] and before[64:576] == after[64:576]
    old = {n: (h, d) for h, n, d in unpack(a[1])}
    new = {n: (h, d) for h, n, d in unpack(b[1])}
    assert new.keys() - old.keys() == {ENTRY}
    assert [n for n in old if old[n] != new[n]] == [b"init\0"]
    assert new[ENTRY][1] == ASSET.read_bytes()
    assert int(new[ENTRY][0][14:22], 16) == 0o100644
    init = new[b"init\0"][1]
    assert init.index(ADDITION) < init.index(b"switch_root /android-root /init selinux_setup")
    (FOLDER / "init.after.sh").write_bytes(init)
    (FOLDER / "boot.before.bin").write_bytes(before)
    (FOLDER / "boot.after.bin").write_bytes(after)
    result = {"before_sha256": hashlib.sha256(before).hexdigest(), "after_sha256": hashlib.sha256(after).hexdigest(), "changed_cpio_entry": "init", "added_cpio_entry": ENTRY[:-1].decode(), "vendor_partition_modified": False, "hardware_boot_test": "pending"}
    (FOLDER / "manifest.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
