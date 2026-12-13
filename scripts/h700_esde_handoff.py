"""修订 H700 分享版的首启桌面交接，保留每个底座自己的安装清单。"""

import re
from pathlib import Path


ASSET = Path(__file__).with_name("assets") / "h700-esde-handoff.sh"
ARMSX2_ASSET = ASSET.with_name("h700-armsx2-roms.sh")


def add_armsx2_rom_directory(text):
    if "com.armsx2.nightly" not in text or "esde_armsx2_roms() {" in text:
        return text
    anchor = "esde_frontend_handoff || fail 'ES-DE home installation or launch failed'\n"
    if text.count(anchor) != 1:
        raise ValueError("找不到添加 PS2 首次游戏目录的启动位置")
    return text.replace(anchor, ARMSX2_ASSET.read_text(encoding="utf-8") + "\n" + anchor +
                        "esde_armsx2_roms || status 'PS2 首次游戏目录将在下次启动时重试'\n", 1)


def configure_esde_handoff(text):
    if "esde_frontend_handoff() {" in text:
        return add_armsx2_rom_directory(text)
    if "share_esde_defaults() {" not in text:
        raise ValueError("镜像缺少 ES-DE 初次配置入口")

    def one(pattern, replacement):
        nonlocal text
        text, count = re.subn(pattern, lambda _: replacement, text, flags=re.MULTILINE)
        if count != 1:
            raise ValueError(f"不匹配的 H700 首启脚本（{count}） {pattern}")

    if "READY=0\n" not in text:
        # RGSP 的历史镜像误删了整段包安装函数，一并还原通用构建器的原函数。
        from integrate_freedeck_h700 import H700_INITIAL_SETUP_SH

        functions = ("usable_home", "install_single", "install_splits", "merge_config")
        if any(f"{name}() {{" in text for name in functions):
            raise ValueError("无法识别不完整的 H700 安装函数")
        base = H700_INITIAL_SETUP_SH
        start = base.index("\nusable_home() {") + 1
        end = base.index("\n", base.index("HOME_NOW=", start)) + 1
        one(r"(?=^# 在首次安装和已初始化的分享版)", base[start:end])

    if re.search(r'^install_single com\.freedeck\.android\.tea "\$PRE/freedeck-tea-', text, re.M):
        # 两款已发布的 ES-DE 镜像有前端资源，却仍引用仅自用版才提供的 Tea APK。
        one(r'^    for VERIFY_PKG in com\.freedeck\.android\.tea (?:org\.es_de\.frontend )?local\.gamma\.freedeckhome ',
            '    for VERIFY_PKG in org.es_de.frontend local.gamma.freedeckhome ')
        one(r'^# 2\. 安装 FreeDeck Tea [^\n]+\ninstall_single com\.freedeck\.android\.tea [^\n]+\n'
            r'install_single local\.gamma\.freedeckhome "\$PRE/Home\.apk"\n[\s\S]*?'
            r"^status 'FreeDeck 配置与封面已就绪，正在安装模拟器与系统优化'$",
            '# 安装 ES-DE 桌面切换入口。\ninstall_single org.es_de.frontend "$PRE/ES-DE.apk"\n'
            'install_single local.gamma.freedeckhome "$PRE/Home.apk"')

    # 首启需要的是用户已解锁、包管理器和共享目录就绪；线下整合卡可能尚未写欢迎标志。
    one(r'^READY=0\n[\s\S]+?^HOME_NOW=.*\n', ASSET.read_text(encoding="utf-8") + '''
READY=0
for ATTEMPT in $(seq 1 120); do
    if [ "$(am get-started-user-state 0 2>/dev/null)" = RUNNING_UNLOCKED ] &&
        [ -d /storage/emulated/0/ES-DE/settings ] && [ -d /storage/emulated/0/ROMs ] &&
        installed android; then READY=1; break; fi
    sleep 1
done
[ "$READY" = 1 ] || fail 'Android user, packages or ES-DE storage not ready; retry on next boot'
''')
    # 将旧版的多次重复标记判断收敛到仅允许已完成设备自行卸载的路径。
    text = re.sub(r'^ *if \[ "\$VERIFY_PKG" = "org\.es_de\.frontend" \].*?then continue; fi\n', '', text, flags=re.M)
    one(r'^        installed "\$VERIFY_PKG" \|\| return 1$', '''        if [ "$VERIFY_PKG" = org.es_de.frontend ] && [ -f "$STATE/complete" ] &&
            [ -f "$STATE/installed.org.es_de.frontend" ] && usable_home "$(esde_resolved_home)"; then continue; fi
        installed "$VERIFY_PKG" || return 1''')
    early = re.search(r'^if \[ -f "\$STATE/complete" \] && verify_packages[^\n]*; then\n', text, flags=re.M)
    if not early:
        raise ValueError("找不到 ES-DE 续装检查点")
    end = text.index("\nfi\n", early.end())
    block = text[early.end():end]
    # 保留已完成镜像原有的模拟器修复项，由专用函数接管桌面判断和切换。
    block = re.sub(r'^ +share_esde_defaults \|\| true\n', '', block, flags=re.M)
    block = re.sub(r'^    if ! usable_home "\$HOME_NOW".*?\n[\s\S]*?^    fi\n', '', block, flags=re.M)
    block = block.replace('/system/bin/sh /system/etc/h700-release/config/apply.sh || fail', 'esde_release_profiles || fail')
    text = text[:early.start()] + """esde_frontend_handoff || fail 'ES-DE home installation or launch failed'
if [ -f "$STATE/complete" ] && esde_verify_packages; then
""" + block + text[end:]
    # 最初的 ES-DE 安装位于基础桌面安装之后，其中的 force-stop 会关闭刚恢复的前端。
    one(r'^(?:if \[ ! -f "\$STATE/installed\.org\.es_de\.frontend" \]; then\n)? *install_single org\.es_de\.frontend "\$PRE/ES-DE\.apk"\n[\s\S]*?^install_single local\.gamma\.freedeckhome "\$PRE/Home\.apk"',
        'install_single local.gamma.freedeckhome "$PRE/Home.apk"')
    one(r'^verify_packages \|\| fail "Final package verification failed: \$VERIFY_PKG"$',
        'esde_verify_packages || fail "Final package verification failed: $VERIFY_PKG"')
    text = text.replace('/system/bin/sh /system/etc/h700-release/config/apply.sh --fresh || fail',
                        'esde_release_profiles --fresh || fail')
    # 具备回读校验的交接已在耗时配置前执行，保留出厂向导完成后的清理。
    one(r'^# 4\. [^\n]+\n[\s\S]*?^usable_home "\$HOME_NOW" \|\| fail [^\n]+$', '''# 结束首次配置，修复中断期间被临时桌面接管的 HOME。
esde_frontend_handoff || fail 'ES-DE home verification failed after setup'
if [ "$(settings --user 0 get secure user_setup_complete)" = 1 ]; then
    pm disable-user --user 0 org.lineageos.setupwizard || true
    pm disable-user --user 0 com.android.tv.provision || true
fi''')
    text = text.replace("am start --user 0 -a android.intent.action.MAIN -c android.intent.category.HOME || true\n", "")
    text = text.replace("            am force-stop org.es_de.frontend || true\n",
                        '            [ -f "$STATE/esde-home-verified-v2" ] || am force-stop org.es_de.frontend || true\n')
    return add_armsx2_rom_directory(text)
