"""修正电视键盘确认键，并提供可恢复的离线首次安装。"""
import gzip
import hashlib
import json
from pathlib import Path

from fix_h700_android13_boot import components, patch_boot
from prepare_h700_init_diagnostic import unpack

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "repair-work/android13-keyboard-initial-setup"
ASSETS = Path(__file__).resolve().parent / "assets"
PAYLOADS = {
    b"grow/h700-initial-setup.rc\0": ASSETS / "h700-initial-setup.rc",
    b"grow/h700-initial-setup.sh\0": ASSETS / "h700-initial-setup.sh",
}
ANCHOR = b"echo '[gamma-handoff] native input retained; incompatible rgp2xbox overridden' >> \"$LOG\"\n"
ADDITION = '''# 复用已建立的 init 覆盖目录，在解析服务前加入可重试的离线安装器。
cp /grow/h700-initial-setup.rc /android-root/metadata/gamma-init/h700-initial-setup.rc ||
    fail 'unable to copy initial setup service'
cp /grow/h700-initial-setup.sh /android-root/metadata/gamma-init/h700-initial-setup.sh ||
    fail 'unable to copy initial setup script'
chmod 0644 /android-root/metadata/gamma-init/h700-initial-setup.rc
chmod 0755 /android-root/metadata/gamma-init/h700-initial-setup.sh
mount -o bind /android-root/metadata/gamma-init/h700-initial-setup.sh /android-root/system/bin/setup.sh ||
    fail 'unable to bind resumable initial setup'
# metadata 为 noexec；仅允许旧安装入口的这一个文件按原调用方式执行。
mount -o remount,bind,exec /android-root/system/bin/setup.sh ||
    fail 'unable to enable initial setup entry point'
echo '[gamma-handoff] TV keyboard DPAD_CENTER; resumable offline setup enabled' >> "$LOG"
'''.encode("utf-8")


def transform(ramdisk):
    entries, out, changed = unpack(ramdisk), bytearray(), set()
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
            changed.add(name)
        elif name == b"grow/h700-ANBERNIC.kl\0":
            assert data.count(b"key 304 ENTER") == 1
            data = data.replace(b"key 304 ENTER", b"key 304 DPAD_CENTER", 1)
            changed.add(name)
        h[54:62] = f"{len(data):08x}".encode("ascii")
        out.extend(h)
        out.extend(name)
        out.extend(b"\0" * (-len(out) % 4))
        out.extend(data)
        out.extend(b"\0" * (-len(out) % 4))
    assert changed == {b"init\0", b"grow/h700-ANBERNIC.kl\0"}
    out.extend(b"\0" * (-len(out) % 512))
    return gzip.compress(bytes(out), compresslevel=6, mtime=0)


if __name__ == "__main__":
    FOLDER.mkdir(parents=True, exist_ok=True)
    before = (ROOT / "repair-work/android13-native-input/boot.after.bin").read_bytes()
    after = patch_boot(before, transform=transform)
    a, b = components(before)[1], components(after)[1]
    assert a[0] == b[0] and a[2:] == b[2:] and before[64:576] == after[64:576]
    old = {n: (h, d) for h, n, d in unpack(a[1])}
    new = {n: (h, d) for h, n, d in unpack(b[1])}
    assert new.keys() - old.keys() == set(PAYLOADS)
    assert {n for n in old if old[n] != new[n]} == {b"init\0", b"grow/h700-ANBERNIC.kl\0"}
    for n, path in PAYLOADS.items():
        assert new[n][1] == path.read_bytes()
    init = new[b"init\0"][1]
    assert b"ANDROID_FILE__dev_kmsg" not in init and b"exec 6" not in init
    (FOLDER / "init.after.sh").write_bytes(init)
    (FOLDER / "boot.before.bin").write_bytes(before)
    (FOLDER / "boot.after.bin").write_bytes(after)
    result = {
        "before_sha256": hashlib.sha256(before).hexdigest(),
        "after_sha256": hashlib.sha256(after).hexdigest(),
        "changed_cpio_entries": ["init", "grow/h700-ANBERNIC.kl"],
        "added_cpio_entries": [n[:-1].decode() for n in PAYLOADS],
        "confirm_key": "DPAD_CENTER",
        "initial_setup": "offline_resumable_launcher_first_no_userdata_wipe",
        "hardware_test": "pending",
    }
    (FOLDER / "manifest.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
