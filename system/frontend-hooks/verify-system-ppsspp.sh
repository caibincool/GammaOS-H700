# 部分 H700/RK3566 固件使用机型签发的 PPSSPP 两个系统 APK，优先使用这两件文件。
verify_system_ppsspp() (
    root=/system/app/H700PPSSPP
    pkg=org.ppsspp.ppsspp
    matching() {
        paths=$(pm path --user 0 "$pkg") || return 1
        [ "$(printf '%s\n' "$paths" | grep -c '^package:')" = 2 ] || return 1
        for name in base.apk split_config.h700core.apk; do
            active=$(printf '%s\n' "$paths" | grep -F "/$name" | head -n 1)
            active=${active#package:}
            [ -f "$root/$name" ] && [ -f "$active" ] || return 1
            [ "$root/$name" = "$active" ] || cmp -s "$root/$name" "$active" || return 1
        done
    }
    matching && return 0
    # 覆盖安装由系统按完整会话提交，失败时保留现有数据和应用。
    pm install-existing --user 0 "$pkg" >/dev/null 2>&1 || true
    matching && return 0
    session=$(pm install-create --user 0 -r -d) || return 1
    session=${session##*[}; session=${session%%]*}
    case "$session" in ''|*[!0-9]*) return 1 ;; esac
    for name in base.apk split_config.h700core.apk; do
        size=$(stat -c %s "$root/$name") && [ "$size" -gt 0 ] &&
            pm install-write -S "$size" "$session" "$name" - < "$root/$name" ||
            { pm install-abandon "$session"; return 1; }
    done
    pm install-commit "$session" || { pm install-abandon "$session"; return 1; }
    matching
)
