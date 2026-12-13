# 仅为系统签发版的空白首选项写入已获读取授权的 PS2 游戏目录。
esde_armsx2_roms() {
    [ -r /system/app/H700ARMSX2/base.apk ] || return 0
    app=/data/user/0/com.armsx2.nightly
    prefs_dir="$app/shared_prefs"
    xml="$prefs_dir/ARMSX2.xml"
    [ -d "$app" ] && [ ! -e "$xml" ] && [ ! -e "$xml.bak" ] || return 0
    installed com.armsx2.nightly || return 0
    pidof com.armsx2.nightly >/dev/null 2>&1 && return 0
    for game in /data/media/0/ROMs/ps2/*.[cC][hH][dD]; do [ -f "$game" ] && break; done
    [ -f "$game" ] || return 0
    owner=$(stat -c '%u:%g' "$app") || return 1
    [ ! -L "$prefs_dir" ] || return 1
    [ -d "$prefs_dir" ] || mkdir -m 0771 "$prefs_dir" || return 1
    if [ "$(stat -c '%u:%g' "$prefs_dir")" != "$owner" ]; then chown "$owner" "$prefs_dir" || return 1; fi
    restorecon -F "$prefs_dir" || return 1
    new=$(mktemp "$prefs_dir/.h700-ps2-XXXXXX") || return 1
    ps2_files=/data/media/0/Android/data/com.armsx2.nightly/files
    pacing_prefs=
    if [ ! -e "$ps2_files/armsx2-settings.json" ] && [ ! -e "$ps2_files/PCSX2-Android.ini" ]; then
        pacing_prefs='    <string name="config.global">{&quot;fpsLimit&quot;:0,&quot;frameSkip&quot;:0,&quot;skipDuplicateFrames&quot;:false,&quot;enableFastBoot&quot;:true,&quot;frameLimitEnable&quot;:true,&quot;nominalSpeedPercent&quot;:100,&quot;renderer&quot;:&quot;opengl&quot;,&quot;customDriverId&quot;:&quot;&quot;}</string>'
    fi
    if ! printf '%s\n' '<?xml version="1.0" encoding="utf-8"?>' '<map>' \
        '    <boolean name="setupComplete" value="true" />' \
        "$pacing_prefs" \
        '    <int name="pad.menu.keycode" value="110" />' \
        '    <int name="pad.menu.keycode.mod" value="0" />' \
        '    <int name="touch.visibilityMode" value="0" />' \
        '    <float name="touch.opacity" value="0.0" />' \
        '    <boolean name="touch.showPauseButton" value="false" />' \
        '    <boolean name="touch.pauseTapToReveal" value="true" />' \
        '    <string name="pad.lstick.mode">analog</string>' \
        '    <string name="pad.rstick.mode">analog</string>' \
        '    <int name="pad.map.circle" value="96" />' \
        '    <int name="pad.map.cross" value="97" />' \
        '    <int name="pad.map.triangle" value="100" />' \
        '    <int name="pad.map.square" value="99" />' \
        '    <string name="romsDirs">[&quot;content://com.android.externalstorage.documents/tree/primary%3AROMs%2Fps2&quot;]</string>' \
        '    <string name="bios">/data/user/0/com.armsx2.nightly/files/bios/40D6C676.bin</string>' \
        '    <string name="biosDir">/data/user/0/com.armsx2.nightly/files/bios</string>' \
        '</map>' > "$new" || ! chown "$owner" "$new" || ! chmod 600 "$new" || ! restorecon -F "$new"; then
        rm -f "$new"
        return 1
    fi
    # 硬链接以“目标不存在”为条件原子创建，保留并发产生的玩家设置与备份。
    if [ ! -e "$xml.bak" ] && ! ln "$new" "$xml" && [ ! -e "$xml" ]; then
        rm -f "$new"
        return 1
    fi
    rm -f "$new"
}
