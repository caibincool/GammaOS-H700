"""把本机型随镜像交付的模拟器交给同一套校验和迁移流程。"""

import re
from pathlib import Path


from h700_paths import RESOURCES_DIR, SYSTEM_DIR

LIBRARY = SYSTEM_DIR / "frontend-hooks" / "bundled-emulator-migration.sh"
PPSSPP_OPENGL = RESOURCES_DIR / "emulators" / "PPSSPP.apk"
BEGIN = "# 模拟器安装库开始\n"
END = "# 模拟器安装库结束\n"
SYSTEM_CHECK = SYSTEM_DIR / "frontend-hooks" / "verify-system-ppsspp.sh"


def library_block():
    return BEGIN + LIBRARY.read_text(encoding="utf-8").rstrip("\n") + "\n" + END


def refresh_library(script):
    if script.count(BEGIN) != 1 or script.count(END) != 1:
        raise ValueError("模拟器安装库边界异常")
    first, tail = script.split(BEGIN, 1)
    _, last = tail.split(END, 1)
    return first + library_block() + last


def with_system_ppsspp(script):
    """校验启用的系统拆分 APK，保留发行固件自身的配置与签名检查。"""
    command = "/system/bin/sh /system/etc/h700-release/config/apply.sh"
    if command not in script or "verify_system_ppsspp ||" in script:
        return script
    check = 'verify_system_ppsspp || fail "Active PPSSPP differs from the signed system APKs"\n'
    script = re.sub(r"(?m)^(\s*)" + re.escape(command), lambda m: m[1] + check + m[1] + command, script)
    return script.replace("verify_packages() {", SYSTEM_CHECK.read_text(encoding="utf-8") +
                          "\nverify_packages() {", 1)


def userdata_install_calls(script, *, delegated=False):
    """移植的 MiniLoong 旧入口可把两个包交还给机型自己的安装器。"""
    marker = "# 模拟器由移植机型的启动入口安装"
    if delegated and marker in script:
        return script
    if delegated:
        script = script.replace('[ -s "$STATE/ra_g.bundled-sha256" ] && '
                                '[ -s "$STATE/ppsspp-bundled.bundled-sha256" ] && ', '', 1)
    for package, filename, mark, pattern in (
        ("com.retroarch.aarch64", "RetroArch_G_v1.22.2.apk", "ra_g",
         r'^if \[ -f "\$PRE/RetroArch_G_v1\.22\.2\.apk" \] && \[ ! -f "\$STATE/ra_g\.done" \]; then\n[\s\S]*?^fi$'),
        ("org.ppsspp.ppsspp", "ppsspp.apk", "ppsspp-bundled",
         r'^if \[ -f "\$PRE/ppsspp\.apk" \] && ! installed org\.ppsspp\.ppsspp; then\n[^\n]*\nfi$'),
    ):
        call = f'install_bundled_emulator "$PRE/{filename}" {package} "$STATE/{mark}" || exit 1'
        if call in script:
            if delegated:
                script = script.replace(call, "true", 1)
            continue
        script, n = re.subn(pattern, lambda _: "true" if delegated else call, script, count=1, flags=re.M)
        if n != 1:
            raise ValueError(f"缺少 {package} 的首启安装入口")
    if delegated:
        script = script.replace("#!/system/bin/sh\n", "#!/system/bin/sh\n" + marker + "\n", 1)
    return script


def with_userdata_emulators(script):
    """升级已有 FreeDeck 和 MiniLoong 首启模板，同时保留原有前端和机型预设。"""
    if BEGIN in script:
        return refresh_library(script)
    script = userdata_install_calls(script)
    script = script.replace('if [ -f "$STATE/complete-', 'if [ -s "$STATE/ra_g.bundled-sha256" ] && '
                            '[ -s "$STATE/ppsspp-bundled.bundled-sha256" ] && [ -f "$STATE/complete-', 1)
    # 用户数据区保留两份目标安装介质，供后续中断恢复及校验。
    script = re.sub(r'(?m)^rm -f "\$PRE/RetroArch_G_v1\.22\.2\.apk" (.*) "\$PRE/ppsspp\.apk"',
                    r'rm -f \1', script)
    return script.replace("installed() {", library_block() + "\ninstalled() {", 1)


def with_h700_emulators(script):
    """系统拆分包由发行流程交付，仅迁移当前机型的首启脚本实际安装的 APK。"""
    script = with_system_ppsspp(script)
    if BEGIN in script:
        return refresh_library(script)
    anchor = "install_single() {\n    PKG=$1\n    APK=$2\n"
    if script.count(anchor) != 1:
        raise ValueError("无法识别 H700 模拟器安装函数")
    block = '''    case "$PKG" in
        com.retroarch.aarch64|org.ppsspp.ppsspp)
            if [ "$PKG" = org.ppsspp.ppsspp ] && [ -f "$PRE/ppsspp.apk" ]; then APK="$PRE/ppsspp.apk"; fi
            if ! installed "$PKG"; then touch "$STATE/fresh.$PKG" || fail "Cannot mark fresh install: $PKG"; fi
            install_bundled_emulator "$APK" "$PKG" "$STATE/bundled.$PKG" || fail "Bundled APK verification failed: $PKG"
            return 0 ;;
    esac
'''
    checks = []
    for package in ("com.retroarch.aarch64", "org.ppsspp.ppsspp"):
        if re.search(r"(?m)^\s*install_single " + re.escape(package) + r" ", script):
            check = f'    [ -s "$STATE/bundled.{package}.bundled-sha256" ] || return 1\n'
            if package == "org.ppsspp.ppsspp":
                check = '    [ -f /system/etc/h700-release/config/apply.sh ] || ' + check.lstrip()
            checks.append(check)
    if checks:
        script = script.replace("verify_packages() {\n", "verify_packages() {\n" + "".join(checks), 1)
    return script.replace(anchor, library_block() + "\n" + anchor + block, 1)
