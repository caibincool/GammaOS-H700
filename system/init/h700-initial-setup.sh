#!/system/bin/sh
# 离线、可重试初始化；先恢复桌面，再安装原镜像附带的应用。
# 不刷分区、不清空数据、不强制飞行模式，不覆盖已有配置或 ROM。
STATE=/data/free-persist/h700-initial-setup
STAGE=/data/local/tmp/h700-initial-staging
LOG=/data/local/tmp/H700_INITIAL_SETUP.log
mkdir -p "$STATE" "$STAGE"
umask 077
exec >>"$LOG" 2>&1
echo "===== H700 initialization $(date) ====="
LOCK="$STATE/lock"
if ! mkdir "$LOCK" 2>/dev/null; then
    OLD_PID=$(cat "$LOCK/pid" 2>/dev/null)
    case "$OLD_PID" in
        ''|*[!0-9]*) ;;
        *)
            if [ "$OLD_PID" != "$$" ] && kill -0 "$OLD_PID" 2>/dev/null &&
               tr '\000' ' ' < "/proc/$OLD_PID/cmdline" | grep -Eq 'h700-initial-setup.sh|/system/bin/setup.sh'; then
                exit 0
            fi
            ;;
    esac
    # 仅清理本安装器的过期锁，不清理用户文件。
    rm -f "$LOCK/pid"
    rmdir "$LOCK" 2>/dev/null || exit 1
    mkdir "$LOCK" || exit 1
fi
echo "$$" > "$LOCK/pid"
trap 'rm -f "$LOCK/pid"; rmdir "$LOCK" 2>/dev/null' EXIT

fail() {
    echo "FAILED: $*"
    printf '%s\n' "$*" > "$STATE/last-error"
    sync
    exit 1
}

status() {
    echo "$(date) $*"
    cmd notification post -t 'GammaOS 初始化' h700_setup "$*" >/dev/null 2>&1 || true
}

installed() {
    pm path --user 0 "$1" 2>/dev/null | grep -q '^package:'
}

verify_packages() {
    for VERIFY_PKG in com.magneticchen.daijishou com.mixplorer com.flycast.emulator \
        org.mupen64plusae.v3.fzurita org.ppsspp.ppsspp com.dsemu.drastic \
        com.aurora.store com.retroarch.aarch64 com.gammaos.displayloading \
        bellavita.toast com.google.android.inputmethod.latin; do
        installed "$VERIFY_PKG" || return 1
    done
}

usable_home() {
    case "$1" in
        *FallbackHome*|*ResolverActivity*|*setupwizard*|*tv.provision*) return 1 ;;
        */*) return 0 ;;
        *) return 1 ;;
    esac
}

install_single() {
    PKG=$1
    APK=$2
    if installed "$PKG"; then
        echo "Present: $PKG"
        return 0
    fi
    [ -r "$APK" ] || fail "Missing bundled APK: $APK"
    status "正在安装 $PKG"
    pm install -r --user 0 "$APK" || fail "APK install failed: $PKG"
    installed "$PKG" || fail "APK not registered: $PKG"
    touch "$STATE/fresh.$PKG"
}

install_splits() {
    PKG=$1
    shift
    SESSION_OUTPUT=$(pm install-create -r --user 0 2>&1) || fail "Unable to create install session: $PKG"
    echo "$SESSION_OUTPUT"
    SESSION=${SESSION_OUTPUT##*[}
    SESSION=${SESSION%%]*}
    case "$SESSION" in ''|*[!0-9]*) fail "Invalid install session: $PKG" ;; esac
    for SPLIT in "$@"; do
        if ! pm install-write "$SESSION" "$(basename "$SPLIT")" "$SPLIT"; then
            pm install-abandon "$SESSION" || true
            fail "Split write failed: $PKG"
        fi
    done
    if ! pm install-commit "$SESSION"; then
        pm install-abandon "$SESSION" || true
        fail "Split commit failed: $PKG"
    fi
    installed "$PKG" || fail "Split package is not registered: $PKG"
    touch "$STATE/fresh.$PKG"
}

merge_config() {
    PKG=$1
    ARCHIVE=$2
    [ -f "$STATE/fresh.$PKG" ] || return 0
    [ ! -f "$STATE/config.$PKG.done" ] || return 0
    DEST="$STAGE/config-$PKG"
    mkdir -p "$DEST"
    case "$ARCHIVE" in
        *.tar.xz) tar -xJf "$ARCHIVE" -C "$DEST" ;;
        *.tar.gz) tar -xzf "$ARCHIVE" -C "$DEST" ;;
        *) fail "Unsupported preset archive: $ARCHIVE" ;;
    esac || fail "Preset extraction failed: $PKG"
    SOURCE="$DEST/data/data/$PKG"
    TARGET="/data/user/0/$PKG"
    if [ -d "$SOURCE" ] && [ -d "$TARGET" ]; then
        OWNER=$(stat -c '%u:%g' "$TARGET") || fail "App owner unavailable: $PKG"
        # 只合并用户配置目录，排除旧 lib、oat、缓存等运行时文件。
        for PART in files databases shared_prefs; do
            if [ -d "$SOURCE/$PART" ]; then
                mkdir -p "$TARGET/$PART"
                cp -an "$SOURCE/$PART/." "$TARGET/$PART/" || fail "Preset merge failed: $PKG/$PART"
            fi
        done
        chown -R "$OWNER" "$TARGET" || fail "Preset ownership failed: $PKG"
        restorecon -RF "$TARGET" || true
    fi
    if [ -d "$DEST/sdcard" ]; then
        mkdir -p /sdcard
        cp -an "$DEST/sdcard/." /sdcard/ || fail "External preset merge failed: $PKG"
    fi
    touch "$STATE/config.$PKG.done"
}

# 等待用户完成原有欢迎向导；不替用户伪造已完成标记。
READY=0
for ATTEMPT in $(seq 1 120); do
    if [ "$(settings get secure user_setup_complete)" = 1 ] &&
       [ "$(settings get global device_provisioned)" = 1 ]; then
        READY=1
        break
    fi
    sleep 5
done
[ "$READY" = 1 ] || fail 'Welcome setup is not complete; retry on next boot'
HOME_NOW=$(cmd package resolve-activity --brief --user 0 -a android.intent.action.MAIN -c android.intent.category.HOME 2>/dev/null | tail -n 1)
# 成功后正常开机仅核对状态，不抢占前台，也不重置用户后来选择的输入法。
if [ -f "$STATE/complete" ] && verify_packages && usable_home "$HOME_NOW"; then
    echo 'Already complete; all bundled packages and home verified'
    exit 0
fi

# 先安装包含全部拆分 APK 的原版 Daijisho，避免安装中断后没有桌面。
if ! installed com.magneticchen.daijishou; then
    status '正在离线恢复 Daijisho 桌面，请暂勿关机'
    mkdir -p "$STAGE/launcher"
    tar -xzf /system/etc/daijisho_408.tar.gz -C "$STAGE/launcher" \
        daijisho_408/com.magneticchen.daijishou.apk \
        daijisho_408/config.arm64_v8a.apk \
        daijisho_408/config.mdpi.apk \
        daijisho_408/config.en.apk || fail 'Launcher extraction failed'
    install_splits com.magneticchen.daijishou \
        "$STAGE/launcher/daijisho_408/com.magneticchen.daijishou.apk" \
        "$STAGE/launcher/daijisho_408/config.arm64_v8a.apk" \
        "$STAGE/launcher/daijisho_408/config.mdpi.apk" \
        "$STAGE/launcher/daijisho_408/config.en.apk"
    installed com.magneticchen.daijishou || fail 'Launcher is not registered'
    touch "$STATE/fresh.com.magneticchen.daijishou"
fi
merge_config com.magneticchen.daijishou /system/etc/daijisho.tar.xz
pm enable --user 0 com.magneticchen.daijishou || fail 'Unable to enable launcher'
HOME_NOW=$(cmd package resolve-activity --brief --user 0 -a android.intent.action.MAIN -c android.intent.category.HOME 2>/dev/null | tail -n 1)
if ! usable_home "$HOME_NOW"; then
    cmd package set-home-activity --user 0 com.magneticchen.daijishou/.app.HomeActivity || fail 'Unable to set home'
fi
am start --user 0 -a android.intent.action.MAIN -c android.intent.category.HOME || fail 'Unable to start home'
status '桌面已恢复，正在补齐应用和预置配置'

install_single com.mixplorer /system/etc/MiXplorer_v6.64.3-API29_B23090720.apk
install_single com.flycast.emulator /system/etc/flycast-release.apk
merge_config com.flycast.emulator /system/etc/flycast.tar.xz
install_single org.mupen64plusae.v3.fzurita /system/etc/mupen64plusae_3.0.335.apk
merge_config org.mupen64plusae.v3.fzurita /system/etc/mupen64plusae.tar.gz
install_single org.ppsspp.ppsspp /system/etc/ppsspp_1.18.1.apk
merge_config org.ppsspp.ppsspp /system/etc/ppsspp.tar.xz
install_single com.dsemu.drastic /system/etc/drastic_r2.6.0.4a.apk
merge_config com.dsemu.drastic /system/etc/drastic.tar.gz
install_single com.aurora.store /system/etc/AuroraStore_4.6.2.apk
merge_config com.aurora.store /system/etc/aurorastore.tar.gz
install_single com.retroarch.aarch64 /system/etc/RetroArch_aarch64.apk
merge_config com.retroarch.aarch64 /system/etc/retroarch.tar.xz
install_single com.gammaos.displayloading /system/etc/gammaos-displayloading.apk
install_single bellavita.toast /system/etc/Toast.apk

# 保留原版 GBoard 安装，但无触屏设备默认继续使用可用方向键操作的 LeanbackIME。
if ! installed com.google.android.inputmethod.latin; then
    status '正在安装备用输入法'
    mkdir -p "$STAGE/keyboard"
    tar -xzf /system/etc/gboard.tar.gz -C "$STAGE/keyboard" \
        sdcard/gboard/base.apk sdcard/gboard/split_config.tvdpi.apk || fail 'Keyboard extraction failed'
    install_splits com.google.android.inputmethod.latin "$STAGE/keyboard/sdcard/gboard/base.apk" \
        "$STAGE/keyboard/sdcard/gboard/split_config.tvdpi.apk"
fi
IME=$(ime list -s | grep '^com.android.inputmethod.leanback/' | head -n 1)
[ -n "$IME" ] || fail 'TV keyboard component is unavailable'
ime enable --user 0 "$IME" || fail 'Unable to enable TV keyboard'
ime set --user 0 "$IME" || fail 'Unable to select TV keyboard'

if [ ! -f "$STATE/roms.done" ]; then
    status '正在合并原版 ROM 目录，只补充缺失文件'
    mkdir -p "$STAGE/roms" /sdcard/ROMs
    tar -xJf /system/etc/roms.tar.xz -C "$STAGE/roms" || fail 'ROM preset extraction failed'
    cp -an "$STAGE/roms/sdcard/ROMs/." /sdcard/ROMs/ || fail 'ROM preset merge failed'
    touch "$STATE/roms.done"
fi

for PKG in org.ppsspp.ppsspp com.retroarch.aarch64; do
    # 沿用原安装器的存储授权；权限已由用户设置或不适用时保留日志继续。
    pm grant "$PKG" android.permission.READ_EXTERNAL_STORAGE || true
    pm grant "$PKG" android.permission.WRITE_EXTERNAL_STORAGE || true
done
pm grant org.mupen64plusae.v3.fzurita android.permission.POST_NOTIFICATIONS || true
pm grant bellavita.toast android.permission.POST_NOTIFICATIONS || true
verify_packages || fail "Final package verification failed: $VERIFY_PKG"
HOME_NOW=$(cmd package resolve-activity --brief --user 0 -a android.intent.action.MAIN -c android.intent.category.HOME 2>/dev/null | tail -n 1)
usable_home "$HOME_NOW" || fail 'No usable home after installation'
mkdir -p /data/setupcompleted
date > "$STATE/complete"
rm -f "$STATE/last-error"
status 'GammaOS 初始化完成'
sync
