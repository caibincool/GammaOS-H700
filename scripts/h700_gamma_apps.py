"""Shared integration for ported Gamma H700 apps (GamepadCheck, Navigation, ReleaseLid)."""
from __future__ import annotations

from pathlib import Path

from fix_h700_boot_and_su_stub import find_ino, to_cyg
from h700_paths import RESOURCES_DIR

GAMMA_APPS_DIR = RESOURCES_DIR / "gamma_apps"

PRIVAPP_LID_XML = """<?xml version="1.0" encoding="utf-8"?>
<permissions>
    <privapp-permissions package="com.gamma.h700.lid">
        <permission name="android.permission.DEVICE_POWER"/>
    </privapp-permissions>
</permissions>
"""

PRIVAPP_ROTATION_XML = """<?xml version="1.0" encoding="utf-8"?>
<permissions>
    <privapp-permissions package="com.h700.rgsp.rotation">
        <permission name="android.permission.SET_ORIENTATION"/>
        <permission name="android.permission.WRITE_SECURE_SETTINGS"/>
        <permission name="android.permission.STATUS_BAR"/>
        <permission name="android.permission.DUMP"/>
    </privapp-permissions>
</permissions>
"""


def _add_file(cmds: list[str], vr, rdir: str, name: str, local_file: Path, ctx_file: Path, mode: str) -> None:
    cmds.append(f'cd "{rdir}"')
    if find_ino(vr, f"{rdir}/{name}") is not None:
        cmds.append(f'rm "{name}"')
    cmds.extend([
        f'write "{to_cyg(local_file)}" "{name}"',
        f'sif "{name}" mode {mode}',
        f'sif "{name}" uid 0',
        f'sif "{name}" gid 0',
        f'ea_set -f "{to_cyg(ctx_file)}" "{name}" security.selinux',
    ])


def patch_gamma_apps_init_sh(txt: str) -> str:
    """Idempotently add GammaNavigation install to h700-initial-setup.sh."""
    if "com.gamma.h700.navtrial" not in txt:
        for line in txt.splitlines():
            if "bellavita.toast" in line and "com.google.android.inputmethod.latin" in line:
                txt = txt.replace(
                    line,
                    line.replace(
                        "bellavita.toast ",
                        "bellavita.toast com.gamma.h700.navtrial ",
                        1,
                    ),
                    1,
                )
                break
        toast_install = "install_single bellavita.toast /system/etc/Toast.apk"
        assert toast_install in txt, "Missing bellavita.toast install_single anchor"
        txt = txt.replace(
            toast_install,
            toast_install + '\ninstall_single com.gamma.h700.navtrial "$PRE/GammaNavigation.apk"',
            1,
        )
    return txt


def build_gamma_apps_vendor_debugfs_cmds(vr, stage: Path) -> list[str]:
    """Stage GammaNavigation in /vendor/preinstall and GammaReleaseLid + H700Rotation in /vendor/priv-app."""
    stage.mkdir(parents=True, exist_ok=True)
    vendor_ctx = stage / "vendor_file.ctx"
    vendor_ctx.write_bytes(b"u:object_r:vendor_file:s0\x00")
    priv_xml = stage / "privapp-permissions-gamma-lid.xml"
    priv_xml.write_text(PRIVAPP_LID_XML, encoding="utf-8", newline="\n")
    rot_xml = stage / "privapp-permissions-h700-rotation.xml"
    rot_xml.write_text(PRIVAPP_ROTATION_XML, encoding="utf-8", newline="\n")

    cmds: list[str] = []
    for rdir in ("/preinstall", "/priv-app", "/priv-app/GammaReleaseLid", "/priv-app/H700Rotation", "/etc/permissions"):
        if find_ino(vr, rdir) is None:
            parent, leaf = rdir.rsplit("/", 1)
            cmds.extend([f'cd "{parent or "/"}"', f'mkdir "{leaf}"', f'sif "{leaf}" mode 040755'])

    if find_ino(vr, "/preinstall/GammaGamepadCheck.apk") is not None:
        cmds.extend(['cd "/preinstall"', 'rm "GammaGamepadCheck.apk"'])
    _add_file(cmds, vr, "/preinstall", "GammaNavigation.apk", GAMMA_APPS_DIR / "GammaNavigation.apk", vendor_ctx, "0100644")
    _add_file(cmds, vr, "/priv-app/GammaReleaseLid", "GammaReleaseLid.apk", GAMMA_APPS_DIR / "GammaReleaseLid.apk", vendor_ctx, "0100644")
    _add_file(cmds, vr, "/etc/permissions", "privapp-permissions-gamma-lid.xml", priv_xml, vendor_ctx, "0100644")
    _add_file(cmds, vr, "/priv-app/H700Rotation", "H700Rotation.apk", GAMMA_APPS_DIR / "H700Rotation.apk", vendor_ctx, "0100644")
    _add_file(cmds, vr, "/etc/permissions", "privapp-permissions-h700-rotation.xml", rot_xml, vendor_ctx, "0100644")
    return cmds
