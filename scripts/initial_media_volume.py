"""在首次安装开始时降低媒体音量。"""

LEGACY_VOLUME = r'''
if [ ! -f "$STATE/initial-media-volume.done" ]; then
    if cmd media_session volume --stream 3 --set 2 >/dev/null 2>&1; then
        touch "$STATE/initial-media-volume.done" || true
    fi
fi
'''
SET_VOLUME = r'''
set_initial_media_volume() {
    if [ ! -f "$STATE/initial-media-volume-level1.done" ] &&
        cmd media_session volume --stream 3 --set 1 >/dev/null 2>&1; then
        touch "$STATE/initial-media-volume-level1.done" || true
    fi
}
set_initial_media_volume
'''


def with_initial_media_volume(script: str, *, retry_at_completion: bool = True) -> str:
    if "set_initial_media_volume()" in script:
        return script
    script = script.replace(LEGACY_VOLUME, "")
    anchor = '\nmkdir -p "$STATE" "$STAGE"'
    if script.count(anchor) != 1:
        raise ValueError("Missing unique first-boot state directory setup")
    end = script.index("\n", script.index(anchor) + 1)
    script = script[:end + 1] + SET_VOLUME + script[end + 1:]
    if retry_at_completion:
        completion = "\nmkdir -p /data/setupcompleted\n"
        if script.count(completion) != 1:
            raise ValueError("Missing unique first-boot completion marker")
        script = script.replace(completion, "\nset_initial_media_volume\n" + completion, 1)
    return script
