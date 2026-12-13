# 前端先接管正常启动，后续模拟器和输入法配置独立保留重试状态。
esde_resolved_home() {
    cmd package resolve-activity --brief --user 0 -a android.intent.action.MAIN \
        -c android.intent.category.HOME 2>/dev/null | tail -n 1 | tr -d '\r'
}

is_esde_home() {
    case "$1" in
        org.es_de.frontend/.MainActivityHomeApp|org.es_de.frontend/org.es_de.frontend.MainActivityHomeApp) return 0 ;;
        *) return 1 ;;
    esac
}

esde_frontend_handoff() {
    home_mark="$STATE/esde-home-verified-v2"
    current_home=$(esde_resolved_home)
    if [ -f "$STATE/complete" ]; then
        # 已正常使用后自行卸载前端或更换桌面的设备，保留玩家的选择。
        if { [ -f "$home_mark" ] || [ -f "$STATE/installed.org.es_de.frontend" ]; } &&
            ! installed org.es_de.frontend && usable_home "$current_home"; then return 0; fi
        if [ -f "$home_mark" ] && usable_home "$current_home"; then return 0; fi
        case "$current_home" in
            local.gamma.freedeckhome/*|com.freedeck.*/*)
                if installed com.freedeck.android.tea || installed com.freedeck.android; then
                    touch "$home_mark"; return $?
                fi ;;
        esac
    fi
    if ! installed org.es_de.frontend; then
        size=$(stat -c '%s' "$PRE/ES-DE.apk") && [ "$size" -gt 0 ] || return 1
        pm install -r --user 0 -S "$size" < "$PRE/ES-DE.apk" || return 1
        installed org.es_de.frontend || return 1
        rm -f "$home_mark" "$STATE/esde_share_defaults.done" || return 1
        touch "$STATE/fresh.org.es_de.frontend" || return 1
    fi
    if [ -f "$home_mark" ] && is_esde_home "$current_home"; then return 0; fi
    share_esde_defaults || return 1
    component=org.es_de.frontend/.MainActivityHomeApp
    cmd package set-home-activity --user 0 "$component" || return 1
    is_esde_home "$(esde_resolved_home)" || return 1
    result=$(am start -W --user 0 -a android.intent.action.MAIN -c android.intent.category.HOME -n "$component" 2>&1) || return 1
    echo "$result"
    case "$result" in *Error:*|*Exception*|*'Status: timeout'*|*'Status: canceled'*|*'does not exist'*) return 1 ;; esac
    touch "$STATE/installed.org.es_de.frontend" "$home_mark"
}

esde_verify_packages() {
    for pass in 1 2 3; do
        verify_packages && return 0
        [ "$pass" = 3 ] || sleep 1
    done
    return 1
}

esde_release_profiles() {
    # 系统签发的脚本负责校验和配置模拟器。仅延后尚未注册的拼音组件。
    profile=/system/etc/h700-release/config/apply.sh
    pending="$STATE/pinyin-registration.pending"
    log_file="$STAGE/h700-release-profile.log"
    if [ -f "$pending" ] && ime list -a -s | grep -qE '^com\.h700\.input\.pinyin/(com\.h700\.input\.pinyin)?\.PinyinService$'; then
        set -- --fresh
    fi
    /system/bin/sh "$profile" "$@" > "$log_file" 2>&1
    profile_rc=$?
    cat "$log_file"
    if [ "$profile_rc" = 0 ]; then
        if [ "${1:-}" = --fresh ]; then rm -f "$pending"; fi
        return 0
    fi
    installed com.h700.input.pinyin &&
        grep -Eq 'Unknown input method com\.h700\.input\.pinyin/\.PinyinService|Unknown id: com\.h700\.input\.pinyin/\.PinyinService' "$log_file" || return "$profile_rc"
    touch "$pending" || return 1
    # 安装器已提交拼音 APK；再执行一次公共配置，确认 PSP 与 Wii 两项均成功。
    /system/bin/sh "$profile" || return 1
    status '模拟器配置已完成；拼音将在输入法服务就绪后重试'
}
