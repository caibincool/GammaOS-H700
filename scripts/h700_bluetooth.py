"""Shared Bluetooth HAL (RTL8821CS UART H5 + HIDL @1.0) integration for H700 GammaOS."""
from __future__ import annotations

from pathlib import Path

from fix_h700_boot_and_su_stub import find_ino, to_cyg
from h700_bluetooth_h4 import fix_library
from h700_bluetooth_h5 import fix_vendor_bridge

from h700_paths import RESOURCES_DIR, SYSTEM_DIR

BT_ASSETS = RESOURCES_DIR / "bluetooth"
BT_RC_FILE = SYSTEM_DIR / "init" / "android.hardware.bluetooth@1.0-service.rc"
BT_XML_FILE = SYSTEM_DIR / "vintf" / "android.hardware.bluetooth@1.0-service.xml"


def _add_file(cmds: list[str], vr, rdir: str, name: str, local_file: Path, ctx_file: Path, mode: str) -> None:
    cmds.append(f'cd "{rdir}"')
    if find_ino(vr, f"{rdir}/{name}") is not None:
        cmds.append(f'rm "{name}"')
    cmds.extend([
        f'write "{to_cyg(local_file)}" "{name}"',
        f'sif "{name}" mode {mode}',
        "sif " + f'"{name}" uid 0',
        "sif " + f'"{name}" gid 0',
        f'ea_set -f "{to_cyg(ctx_file)}" "{name}" security.selinux',
    ])

BT_DISABLE_BLOCK = (
    "cp /grow/h700-bluetooth-unavailable.xml /android-root/metadata/gamma-vendor-permissions/h700-bluetooth-unavailable.xml\n"
    "chmod 0644 /android-root/metadata/gamma-vendor-permissions/h700-bluetooth-unavailable.xml\n"
    "mount -o bind /android-root/metadata/gamma-vendor-permissions /android-root/vendor/etc/permissions ||\n"
    "    fail 'unable to bind H700 hardware permissions'\n"
)


def enable_bluetooth_in_ramdisk(
    entries: list[tuple[str, tuple[int, ...], bytes]],
) -> list[tuple[str, tuple[int, ...], bytes]]:
    """Remove h700-bluetooth-unavailable.xml restriction from boot ramdisk /init."""
    out: list[tuple[str, tuple[int, ...], bytes]] = []
    for name, meta, data in entries:
        if name == "grow/h700-bluetooth-unavailable.xml":
            continue
        if name == "init":
            txt = data.decode("utf-8")
            if BT_DISABLE_BLOCK in txt:
                txt = txt.replace(BT_DISABLE_BLOCK, "", 1)
                txt = txt.replace(
                    "echo '[gamma-handoff] H700 key layouts, TV density 120, Bluetooth unavailable' >> \"$LOG\"",
                    "echo '[gamma-handoff] H700 key layouts, TV density 120, Bluetooth enabled' >> \"$LOG\"",
                    1,
                )
                data = txt.encode("utf-8")
        out.append((name, meta, data))
    return out


def build_bt_vendor_debugfs_cmds(vr, stage: Path) -> list[str]:
    """Build debugfs commands to install Bluetooth HAL binaries, init rc, and VINTF manifest into vendor."""
    stage.mkdir(parents=True, exist_ok=True)
    vendor_ctx = stage / "vendor_file.ctx"
    vendor_ctx.write_bytes(b"u:object_r:vendor_file:s0\x00")
    hal_bt_ctx = stage / "hal_bt_exec.ctx"
    hal_bt_ctx.write_bytes(b"u:object_r:hal_bluetooth_default_exec:s0\x00")

    cmds: list[str] = []
    for rdir in ("/bin/hw", "/lib64/hw", "/etc/init", "/etc/vintf/manifest", "/etc/bluetooth"):
        if find_ino(vr, rdir) is None:
            parent, leaf = rdir.rsplit("/", 1)
            cmds.extend([f'cd "{parent or "/"}"', f'mkdir "{leaf}"', f'sif "{leaf}" mode 040755'])

    bdaddr_file = stage / "bdaddr"
    bdaddr_file.write_text("22:22:48:70:00:01\n", encoding="utf-8")
    _add_file(cmds, vr, "/etc/bluetooth", "bdaddr", bdaddr_file, vendor_ctx, "0100644")

    bprop_ino = vr.lookup("/build.prop")
    bprop_lines = (
        vr.read_file(bprop_ino).decode("utf-8", "replace").splitlines()
        if bprop_ino is not None
        else []
    )
    bprop_lines = [
        line
        for line in bprop_lines
        if not line.startswith(("ro.bt.bdaddr_path=", "persist.service.bdroid.bdaddr="))
    ]
    bprop_lines.extend([
        "ro.bt.bdaddr_path=/vendor/etc/bluetooth/bdaddr",
        "persist.service.bdroid.bdaddr=22:22:48:70:00:01",
    ])
    bprop_file = stage / "build.prop"
    bprop_file.write_text("\n".join(bprop_lines) + "\n", encoding="utf-8")
    _add_file(cmds, vr, "/", "build.prop", bprop_file, vendor_ctx, "0100644")

    bridge = stage / "libbt-vendor.so"
    bridge.write_bytes(fix_vendor_bridge((BT_ASSETS / bridge.name).read_bytes()))
    _add_file(cmds, vr, "/lib64", bridge.name, bridge, vendor_ctx, "0100644")
    _add_file(cmds, vr, "/bin", "h700-bt-wake", BT_ASSETS / "h700-bt-wake", vendor_ctx, "0100755")
    impl_name = "android.hardware.bluetooth@1.0-impl.so"
    patched_impl = stage / impl_name
    patched_impl.write_bytes(fix_library((BT_ASSETS / impl_name).read_bytes()))
    _add_file(
        cmds, vr, "/lib64/hw", impl_name, patched_impl, vendor_ctx, "0100644",
    )
    _add_file(
        cmds, vr, "/bin/hw", "android.hardware.bluetooth@1.0-service",
        BT_ASSETS / "android.hardware.bluetooth@1.0-service", hal_bt_ctx, "0100755",
    )
    _add_file(
        cmds, vr, "/etc/init", "android.hardware.bluetooth@1.0-service.rc",
        BT_RC_FILE, vendor_ctx, "0100644",
    )
    _add_file(
        cmds, vr, "/etc/vintf/manifest", "android.hardware.bluetooth@1.0-service.xml",
        BT_XML_FILE, vendor_ctx, "0100644",
    )
    return cmds
