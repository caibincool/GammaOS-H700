# 空卡只写入尚不存在的应用首选项，避免覆盖玩家配置。
esde_azahar_setup() (
    set -eu
    app=io.github.rfandango.azahar
    home=/data/user/0/$app
    cfg=/system/etc/h700-release/config
    [ -f "$cfg/azahar-prefs.xml" ] || exit 0
    [ ! -e "$STATE/azahar-1212.done" ] || exit 0
    [ -d "$home" ] && [ ! -L "$home" ] || exit 1
    if pidof "$app" >/dev/null; then exit 1; fi
    owner=$(stat -c '%u:%g' "$home")
    install_once() {
        parent=${2%/*}
        [ ! -L "$parent" ] || exit 1
        mkdir -p "$parent"
        chown "$owner" "$parent"
        chmod 0700 "$parent"
        if [ ! -e "$2" ] && [ ! -e "$2.bak" ]; then
            tmp=$(mktemp "$parent/.esde-XXXXXX")
            cp "$1" "$tmp"
            chmod 0600 "$tmp"
            chown "$owner" "$tmp"
            ln "$tmp" "$2" || { rm -f "$tmp"; exit 1; }
            rm -f "$tmp"
        fi
        restorecon -RF "$parent"
    }
    if [ -f "$cfg/libvulkan_malisx2.so" ]; then
        if [ ! -d "$home/files" ]; then
            mkdir "$home/files"
            chown "$owner" "$home/files"
            restorecon "$home/files"
        fi
        for item in libvulkan_malisx2.so meta.json; do
            install_once "$cfg/$item" "$home/files/gpu_driver/$item"
        done
    fi
    install_once "$cfg/azahar-prefs.xml" "$home/shared_prefs/${app}_preferences.xml"
    touch "$STATE/azahar-1212.done"
)
