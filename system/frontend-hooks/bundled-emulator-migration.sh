# 以镜像提供的 APK 为准。异签包卸载前备份安装文件和应用数据，断电后从同一份备份继续。
install_bundled_emulator() (
    # 调用方可启用 errexit。覆盖安装的预期冲突必须由本函数检查退出码。
    set +e
    apk=$1 pkg=$2 mark=$3
    case "$pkg" in com.retroarch.aarch64|org.ppsspp.ppsspp) ;; *) return 1 ;; esac
    umask 077
    base=/data/local/bundled-emulator-migration
    mkdir -p "$base" && [ ! -L "$base" ] && [ "$(stat -c '%u' "$base")" = 0 ] &&
        chmod 0700 "$base" && mkdir -p "${mark%/*}" || return 1
    tx=$base/$pkg
    boot=$(cat /proc/sys/kernel/random/boot_id) && [ -n "$boot" ] || return 1
    lock=$base/$pkg.$boot.lock
    mkdir "$lock" || return 1
    trap 'rmdir "$lock" 2>/dev/null' EXIT
    sha() { value=$(sha256sum "$1") && echo "${value%% *}"; }
    paths() { pm path --user 0 "$pkg" 2>/dev/null; }
    current() {
        list=$(paths) || return 1
        base_apk=$(printf '%s\n' "$list" | grep '/base\.apk$' | head -n 1)
        [ -n "$base_apk" ] || base_apk=$(printf '%s\n' "$list" | head -n 1)
        case "$base_apk" in package:/*) sha "${base_apk#package:}" ;; *) return 1 ;; esac
    }
    single() {
        bytes=$(stat -c '%s' "$1") && [ "$bytes" -gt 0 ] &&
            pm install -r --user 0 -S "$bytes" < "$1"
    }
    finish_target() {
        [ "$(current)" = "$target" ] || return 1
        printf '%s\n' "$target" > "$mark.bundled-sha256.new" &&
            mv "$mark.bundled-sha256.new" "$mark.bundled-sha256" &&
            touch "$mark.done" && rm -f "$mark.keep-existing" && sync
    }
    if [ -f "$apk" ]; then
        target=$(sha "$apk") || return 1
    else
        # 早期脚本可能已清理安装介质。只有确实核验过的目标包可以通过。
        [ ! -d "$tx" ] && [ -s "$mark.bundled-sha256" ] || return 1
        target=$(cat "$mark.bundled-sha256")
        [ -n "$target" ] && [ "$(current)" = "$target" ]
        return $?
    fi
    if [ ! -d "$tx" ]; then
        if [ "$(current)" = "$target" ]; then finish_target; return $?; fi
        output=$(single "$apk" 2>&1)
        result=$?
        echo "$output"
        if [ "$result" = 0 ]; then finish_target; return $?; fi
        case "$output" in
            *INSTALL_FAILED_UPDATE_INCOMPATIBLE*|*INSTALL_FAILED_VERSION_DOWNGRADE*) ;;
            *) return 1 ;;
        esac
    fi

    # 只替换用户 0 的普通应用。多用户和系统预装包需要独立处理。
    users=$(pm list users) && echo "$users" | grep -q 'UserInfo{0:' || return 1
    if echo "$users" | grep 'UserInfo{' | grep -qv 'UserInfo{0:'; then return 1; fi
    [ -d /data/media/0 ] || return 1
    stay=$base/$pkg.preparing
    tree_copy() {
        from=$1 to=$2 scope=$3
        mkdir -p "$to" || return 1
        for entry in "$from"/* "$from"/.[!.]* "$from"/..?*; do
            [ -e "$entry" ] || [ -L "$entry" ] || continue
            item=${entry##*/}
            case "$scope/$item" in private/lib|private/cache|private/code_cache) continue ;; esac
            cp -a "$entry" "$to/" || return 1
        done
    }
    hashes() (
        cd "$1" || return 1
        if [ "$2" = private ]; then
            find . \( -path ./lib -o -path ./cache -o -path ./code_cache \) -prune -o -type f -exec sha256sum '{}' +
        else
            find . -type f -exec sha256sum '{}' +
        fi
    )
    verify_data() (
        [ -s "$2" ] || return 0
        cd "$1" && sha256sum -c "$2" >/dev/null
    )
    backup_dir() {
        source=$1 key=$2 scope=$3
        [ -e "$source" ] || return 0
        [ -d "$source" ] && [ ! -L "$source" ] || return 1
        stat -c '%u:%g %a' "$source" > "$stay/$key.mode" &&
            hashes "$source" "$scope" > "$stay/$key.files" &&
            tree_copy "$source" "$stay/data/$key" "$scope" &&
            verify_data "$stay/data/$key" "$stay/$key.files" &&
            printf '%s|%s|%s\n' "$key" "$scope" "$source" >> "$stay/locations"
    }
    if [ ! -d "$tx" ]; then
        old=$(current) && [ -n "$old" ] && [ -d "/data/user/0/$pkg" ] || return 1
        am force-stop --user 0 "$pkg" || return 1
        rm -rf "$stay" && mkdir -p "$stay/apks" "$stay/data" || return 1
        printf '%s\n' "$old" > "$stay/old" && printf '%s\n' "$target" > "$stay/target" &&
            paths > "$stay/paths" && : > "$stay/locations" || return 1
        while IFS= read -r line; do
            case "$line" in package:/data/app/*/*.apk) ;; *) return 1 ;; esac
            file=${line#package:}
            dest=$stay/apks/${file##*/}
            [ ! -e "$dest" ] && cp "$file" "$dest" && cmp -s "$file" "$dest" || return 1
        done < "$stay/paths"
        [ -s "$stay/apks/base.apk" ] && [ "$(sha "$stay/apks/base.apk")" = "$old" ] || return 1
        backup_dir "/data/user/0/$pkg" ce private &&
            backup_dir "/data/user_de/0/$pkg" de private || return 1
        for volume in /data/media/0 /mnt/media_rw/*; do
            [ -d "$volume" ] || continue
            id=${volume##*/}
            case "$id" in *[!a-zA-Z0-9_-]*) return 1 ;; esac
            for folder in data obb media; do
                backup_dir "$volume/Android/$folder/$pkg" "$id-$folder" external || return 1
            done
        done
        sync && mv "$stay" "$tx" && sync || return 1
    fi
    # 此处开始允许卸载。所有 APK 和文件校验都在备份目录发布之前完成。
    [ "$(cat "$tx/target")" = "$target" ] || return 1
    old=$(cat "$tx/old") && [ -n "$old" ] || return 1
    remap_media_groups() {
        before_uid=$(cut -d: -f1 "$tx/ce.mode") &&
            after_uid=$(stat -c '%u' "/data/user/0/$pkg") || return 1
        [ "$before_uid" != "$after_uid" ] || return 0
        [ "$before_uid" -ge 10000 ] && [ "$before_uid" -lt 20000 ] &&
            [ "$after_uid" -ge 10000 ] && [ "$after_uid" -lt 20000 ] || return 1
        # 用户 0 的外部数据组和 OBB 组分别从 30000 和 40000 起算。
        # 只替换此应用的旧派生组，保留 media_rw、其他组及目录的 setgid 位。
        for delta in 20000 30000; do
            before_gid=$((before_uid + delta))
            after_gid=$((after_uid + delta))
            find "$1" -group "$before_gid" -exec sh -c '
                group=$1; shift
                for path do
                    if [ -L "$path" ]; then
                        chgrp -h "$group" "$path" || exit 1
                    else
                        mode=$(stat -c %a "$path") && chgrp "$group" "$path" &&
                            chmod "$mode" "$path" || exit 1
                    fi
                done' sh "$after_gid" '{}' + || return 1
        done
    }
    restore_data() {
        am force-stop --user 0 "$pkg" || return 1
        while IFS='|' read -r key scope dest; do
            if [ "$scope" = private ]; then
                [ -d "$dest" ] && owner=$(stat -c '%u:%g' "$dest") || return 1
            else
                prefix=${dest%/Android/*}
                [ -d "$prefix" ] && mkdir -p "$dest" || return 1
                read -r owner mode < "$tx/$key.mode" || return 1
                [ "$(stat -c '%u:%g' "$dest")" = "$owner" ] || chown "$owner" "$dest" || return 1
                [ "$(stat -c '%a' "$dest")" = "$mode" ] || chmod "$mode" "$dest" || return 1
            fi
            tree_copy "$tx/data/$key" "$dest" "$scope" || return 1
            if [ "$scope" = private ]; then
                for original in "$tx/data/$key"/* "$tx/data/$key"/.[!.]* "$tx/data/$key"/..?*; do
                    [ -e "$original" ] || [ -L "$original" ] || continue
                    chown -hR "$owner" "$dest/${original##*/}" || return 1
                done
                restorecon -RF "$dest" || return 1
            else
                case "$dest" in /data/media/0/*)
                    remap_media_groups "$dest" && restorecon -RF "$dest" || return 1 ;;
                esac
            fi
            verify_data "$dest" "$tx/$key.files" || return 1
        done < "$tx/locations"
    }
    install_old() {
        set -- "$tx"/apks/*.apk
        if [ "$#" = 1 ]; then single "$1"; return $?; fi
        info=$(pm install-create -r --user 0) || return 1
        session=${info##*[}; session=${session%%]*}
        case "$session" in ''|*[!0-9]*) return 1 ;; esac
        for file in "$@"; do
            bytes=$(stat -c '%s' "$file") &&
                pm install-write -S "$bytes" "$session" "${file##*/}" - < "$file" ||
                { pm install-abandon "$session"; return 1; }
        done
        pm install-commit "$session" || { pm install-abandon "$session"; return 1; }
    }
    now=$(current)
    case "$now" in
        "$target") ;;
        "$old"|'')
            if [ "$now" = "$old" ]; then pm uninstall "$pkg" || return 1; fi
            if ! single "$apk" || [ "$(current)" != "$target" ]; then
                echo "Bundled install failed, restoring previous $pkg"
                if [ -z "$(current)" ] && install_old && [ "$(current)" = "$old" ] && restore_data && sync; then
                    rm -rf "$tx"
                fi
                return 1
            fi ;;
        *) echo "Package changed during migration: $pkg"; return 1 ;;
    esac
    restore_data && finish_target && rm -rf "$tx"
)
