# 版本号与本批 MMJR2 首启复制逻辑一致，避免经典手柄被双节棍覆盖。
esde_wii_classic() (
    set -eu
    pkg=org.dolphinemu.mmjr
    home=/data/user/0/$pkg
    dir=$home/shared_prefs
    file=$dir/org.dolphinemu.mmjr_preferences.xml
    [ ! -f "$STATE/wii-classic-v5.done" ] || exit 0
    [ -d "$home" ] && [ ! -L "$home" ] && [ ! -L "$dir" ] || exit 1
    [ -s /data/media/0/mmjr2-vbi/Config/WiimoteNew.ini ] || exit 1
    if ! [ -e "$file" ] && ! [ -e "$file.bak" ]; then
        if pidof "$pkg" >/dev/null; then exit 1; fi
        owner=$(stat -c '%u:%g' "$home")
        mkdir -p "$dir"
        chown "$owner" "$dir"
        chmod 0700 "$dir"
        tmp=$(mktemp "$dir/.wii-XXXXXX")
        trap 'rm -f "$tmp"' EXIT
        printf '%s\n' '<?xml version="1.0" encoding="utf-8" standalone="yes" ?>' '<map>' \
            '    <int name="WiimoteNewVersion" value="5" />' \
            '    <int name="wiiController" value="4" />' '</map>' >"$tmp"
        chown "$owner" "$tmp"
        chmod 0600 "$tmp"
        ln "$tmp" "$file"
        restorecon -RF "$dir"
    fi
    touch "$STATE/wii-classic-v5.done"
)
