"""覆盖非 H700 的排他输入转换器，保留原生输入与独立事件记录。"""
import gzip
import hashlib
import json
from pathlib import Path
from fix_h700_android13_boot import components, patch_boot
from prepare_h700_init_diagnostic import unpack

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "repair-work/android13-native-input"
ASSETS = Path(__file__).resolve().parent / "assets"
PAYLOADS = {
    b"grow/h700-native-input.rc\0": ASSETS / "h700-native-input.rc",
    b"grow/h700-input-status.sh\0": ASSETS / "h700-input-status.sh",
}
ANCHOR = b"echo '[gamma-handoff] H700 key layouts, TV density 120, Bluetooth unavailable' >> \"$LOG\"\n"
ADDITION = '''# 在 Android 解析 init 配置前覆盖 rgp2xbox，禁止排他抓取 H700 原生按键。
mkdir -p /android-root/metadata/gamma-init
cp -a /android-root/system/etc/init/. /android-root/metadata/gamma-init/ ||
    fail 'unable to copy Android init configuration'
cp /grow/h700-native-input.rc /android-root/metadata/gamma-init/h700-native-input.rc
cp /grow/h700-input-status.sh /android-root/metadata/gamma-init/h700-input-status.sh
chmod 0644 /android-root/metadata/gamma-init/h700-native-input.rc
chmod 0755 /android-root/metadata/gamma-init/h700-input-status.sh
mount -o bind /android-root/metadata/gamma-init /android-root/system/etc/init ||
    fail 'unable to bind H700 native input configuration'
echo '[gamma-handoff] native input retained; incompatible rgp2xbox overridden' >> "$LOG"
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
    before = (ROOT / "repair-work/android13-controls-display/boot.after.bin").read_bytes()
    after = patch_boot(before, transform=transform)
    a, b = components(before)[1], components(after)[1]
    assert a[0] == b[0] and a[2:] == b[2:] and before[64:576] == after[64:576]
    old = {n: (h, d) for h, n, d in unpack(a[1])}
    new = {n: (h, d) for h, n, d in unpack(b[1])}
    assert new.keys() - old.keys() == set(PAYLOADS)
    assert [n for n in old if old[n] != new[n]] == [b"init\0"]
    for n, path in PAYLOADS.items():
        assert new[n][1] == path.read_bytes()
    init = new[b"init\0"][1]
    assert b"ANDROID_FILE__dev_kmsg" not in init and b"exec 6" not in init
    (FOLDER / "init.after.sh").write_bytes(init)
    (FOLDER / "boot.before.bin").write_bytes(before)
    (FOLDER / "boot.after.bin").write_bytes(after)
    result = {"before_sha256": hashlib.sha256(before).hexdigest(), "after_sha256": hashlib.sha256(after).hexdigest(), "changed_cpio_entry": "init", "added_cpio_entries": [n[:-1].decode() for n in PAYLOADS], "rgp2xbox": "override_with_oneshot_noop", "input_trace_seconds": 120, "hardware_test": "pending"}
    (FOLDER / "manifest.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
