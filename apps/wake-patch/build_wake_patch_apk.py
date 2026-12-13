"""Build universal H700-Wake-Patch.apk (local.gamma.h700wake) to disable/rollback h700-power-opt.rc on rooted H700 GammaOS devices."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
from h700_paths import OUTPUT_DIR, WORK_DIR, android_build_tool, android_keystore

OUT_APK = OUTPUT_DIR / "apps" / "H700-Wake-Patch.apk"
WORK = WORK_DIR / "build-h700-wake-patch"
TEMPLATE_DIR = WORK_DIR / "wake-patch-inspect"

APKTOOL = android_build_tool("APKTOOL", "apktool")
ZIPALIGN = android_build_tool("ZIPALIGN", "zipalign")
APKSIGNER = android_build_tool("APKSIGNER", "apksigner")
KEYSTORE = android_keystore()

MANIFEST_XML = """<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android"
    package="local.gamma.h700wake"
    android:versionCode="5"
    android:versionName="5.0">
    <application
        android:label="H700 唤醒补丁"
        android:theme="@android:style/Theme.Material.NoActionBar">
        <activity
            android:exported="true"
            android:name="local.gamma.h700wake.Main">
            <intent-filter>
                <action android:name="android.intent.action.MAIN"/>
                <category android:name="android.intent.category.LAUNCHER"/>
            </intent-filter>
        </activity>
    </application>
</manifest>
"""

APKTOOL_YML = """version: 3.0.3
apkFileName: H700-Wake-Patch.apk
usesFramework:
  ids:
  - 1
sdkInfo:
  minSdkVersion: 24
  targetSdkVersion: 33
versionInfo:
  versionCode: 5
  versionName: 5.0
"""

PATCH_SCRIPT = r"""#!/system/bin/sh
# 在已刷机的全部 H700 GammaOS 设备上停用/恢复调频服务，保留原文件和回滚入口。
set -eu
rc=/vendor/etc/init/h700-power-opt.rc
backup=/data/local/tmp/h700-power-opt.rc.before
[ "$(id -u)" = 0 ] || { echo "Root is required"; exit 1; }
case "${1:-disable}" in
    disable)
        [ -f "$rc" ] || { echo "Power governor service is absent (already disabled)."; exit 0; }
        grep -q '^service h700-power-opt ' "$rc" ||
            { echo "Service declaration is already inactive."; exit 0; }
        if [ -e "$backup" ]; then
            cmp -s "$rc" "$backup" || { echo "Existing backup differs"; exit 1; }
        else
            umask 077
            cp "$rc" "$backup"
        fi
        ;;
    rollback)
        [ -f "$rc" ] && [ -f "$backup" ] &&
            grep -q '^service h700-power-opt ' "$backup" ||
            { echo "Original service backup is missing"; exit 1; }
        ;;
    *) echo "Usage: h700-wake-patch [disable|rollback]"; exit 1 ;;
esac

tmp=$(mktemp /data/local/tmp/h700-power-opt.XXXXXX)
remounted=0
cleanup() {
    rm -f "$tmp"
    if [ "$remounted" = 1 ]; then
        mount -o remount,ro /vendor || echo "Could not restore the read-only vendor mount"
    fi
}
trap cleanup EXIT
if [ "${1:-disable}" = rollback ]; then
    cp "$backup" "$tmp"
else
    # 原位改写且保持等长，保留 inode、权限和 SELinux 标签。
    LC_ALL=C awk '{if (length($0)) printf "#%*s\n", length($0)-1, ""; else print ""}' "$backup" > "$tmp"
fi
[ "$(wc -c < "$tmp")" -eq "$(wc -c < "$rc")" ] ||
    { echo "Unexpected configuration size"; exit 1; }
options=$(awk '$2=="/vendor"{print $4; exit}' /proc/mounts)
case ",$options," in
    *,rw,*) ;;
    *,ro,*) mount -o remount,rw /vendor || { echo "Vendor is read-only. Use the offline image patch."; exit 1; }
            remounted=1 ;;
    *) echo "Dedicated vendor mount is unavailable. Use the offline image patch."; exit 1 ;;
esac
if ! dd if="$tmp" of="$rc" conv=notrunc 2>/dev/null || ! cmp -s "$tmp" "$rc"; then
    dd if="$backup" of="$rc" conv=notrunc 2>/dev/null
    sync
    echo "Write verification failed. Original config restored."
    exit 1
fi
sync
echo "Configuration verified. Reboot to apply."
"""


def smali_escape(text: str) -> str:
    out: list[str] = []
    for ch in text:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ord(ch) < 0x80:
            out.append(ch)
        else:
            out.append(f"\\u{ord(ch):04x}")
    return "".join(out)


def build_apk() -> Path:
    assert TEMPLATE_DIR.is_dir(), f"Missing decompiled template: {TEMPLATE_DIR}"
    if WORK.exists():
        shutil.rmtree(WORK)
    src_dir = WORK / "src"
    shutil.copytree(TEMPLATE_DIR, src_dir)
    for extra in ("original", "build", "dist"):
        p = src_dir / extra
        if p.exists():
            shutil.rmtree(p)

    (src_dir / "AndroidManifest.xml").write_text(MANIFEST_XML, encoding="utf-8", newline="\n")
    (src_dir / "apktool.yml").write_text(APKTOOL_YML, encoding="utf-8", newline="\n")

    old_smali = src_dir / "smali" / "local" / "gamma" / "rg28xxwake" / "Main.smali"
    new_smali = src_dir / "smali" / "local" / "gamma" / "h700wake" / "Main.smali"
    new_smali.parent.mkdir(parents=True, exist_ok=True)
    smali = old_smali.read_text(encoding="utf-8")
    shutil.rmtree(old_smali.parent)

    smali = smali.replace("local/gamma/rg28xxwake", "local/gamma/h700wake")
    smali = smali.replace(
        '"RG28XX \\u5524\\u9192\\u8865\\u4e01"',
        f'"{smali_escape("H700 唤醒补丁")}"',
    )
    smali = smali.replace(
        '"\\u8bf7\\u786e\\u8ba4\\u8bbe\\u5907\\u4e3a RG28XX\\u3002\\u64cd\\u4f5c\\u9700\\u8981 root\\uff0c\\u6210\\u529f\\u540e\\u8bf7\\u624b\\u52a8\\u91cd\\u542f\\u3002"',
        f'"{smali_escape("适用于全部 H700 GammaOS 机型（停用息屏降频服务，修复待机唤醒黑屏）。操作需要 root，成功后请手动重启。")}"',
    )

    lines = smali.splitlines()
    replaced = 0
    for i, line in enumerate(lines):
        if line.startswith('    const-string v0, "exec /system/bin/sh -c '):
            if "wake-patch rollback" in line:
                cmd = f"exec /system/bin/sh -c '{PATCH_SCRIPT}' wake-patch rollback"
            else:
                cmd = f"exec /system/bin/sh -c '{PATCH_SCRIPT}' wake-patch disable"
            lines[i] = f'    const-string v0, "{smali_escape(cmd)}"'
            replaced += 1
    assert replaced == 2, f"Expected 2 shell commands, replaced {replaced}"
    new_smali.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")

    unsigned = WORK / "unsigned.apk"
    aligned = WORK / "aligned.apk"
    OUT_APK.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["java", "-jar", APKTOOL, "b", str(src_dir), "-o", str(unsigned)], check=True)
    subprocess.run([ZIPALIGN, "-f", "-p", "4", str(unsigned), str(aligned)], check=True)
    subprocess.run([
        "java", "-jar", APKSIGNER, "sign",
        "--ks", str(KEYSTORE),
        "--ks-key-alias", "androiddebugkey",
        "--ks-pass", "pass:android",
        "--key-pass", "pass:android",
        "--out", str(OUT_APK),
        str(aligned),
    ], check=True)
    subprocess.run([ZIPALIGN, "-c", "-p", "4", str(OUT_APK)], check=True)
    subprocess.run(["java", "-jar", APKSIGNER, "verify", "--print-certs", str(OUT_APK)], check=True)
    print(f"Built {OUT_APK} ({OUT_APK.stat().st_size:,} bytes)")
    return OUT_APK


if __name__ == "__main__":
    build_apk()
