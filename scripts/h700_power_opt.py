"""Standby power optimization for H700 GammaOS: switch CPU/GPU governors to powersave when screen is off."""
from __future__ import annotations

from pathlib import Path

from fix_h700_boot_and_su_stub import find_ino, to_cyg

POWER_OPT_RC = """on property:sys.boot_completed=1
    start h700-power-opt

service h700-power-opt /vendor/bin/sh /vendor/bin/h700-power-governor.sh
    class late_start
    user root
    group root system
    disabled
    seclabel u:r:su:s0
"""

POWER_GOVERNOR_SH = """#!/vendor/bin/sh
# Switch CPU/GPU governors to powersave during screen-off standby, restore performance when awake.

set_cpu_gov() {
    GOV=$1
    for P in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do
        [ -w "$P" ] && echo "$GOV" > "$P" 2>/dev/null || true
    done
}

set_gpu_gov() {
    GOV=$1
    FALLBACK=$2
    for DEV in /sys/class/misc/mali0/device/devfreq/* /sys/class/devfreq/*gpu* /sys/class/devfreq/*mali*; do
        [ -w "$DEV/governor" ] || continue
        if [ "$GOV" = "performance" ] && [ -r "$DEV/available_frequencies" ] && [ -w "$DEV/min_freq" ]; then
            MAX_F=$(tr ' ' '\n' < "$DEV/available_frequencies" | awk 'NF && $1+0>m{m=$1+0} END{print m}')
            if [ -n "$MAX_F" ]; then
                [ -w "$DEV/max_freq" ] && echo "$MAX_F" > "$DEV/max_freq" 2>/dev/null || true
                echo "$MAX_F" > "$DEV/min_freq" 2>/dev/null || true
            fi
        elif [ "$GOV" = "powersave" ] && [ -r "$DEV/available_frequencies" ] && [ -w "$DEV/min_freq" ]; then
            MIN_F=$(tr ' ' '\n' < "$DEV/available_frequencies" | awk 'NF && (m=="" || $1+0<m){m=$1+0} END{print m}')
            if [ -n "$MIN_F" ]; then
                echo "$MIN_F" > "$DEV/min_freq" 2>/dev/null || true
            fi
        fi
        if ! echo "$GOV" > "$DEV/governor" 2>/dev/null && [ -n "$FALLBACK" ]; then
            echo "$FALLBACK" > "$DEV/governor" 2>/dev/null || true
        fi
    done
}

is_screen_on() {
    if [ -r /sys/class/disp/disp/attr/sys ]; then
        if grep -q 'backlight([[:space:]]*0)' /sys/class/disp/disp/attr/sys 2>/dev/null; then
            return 1
        fi
        return 0
    fi
    for BL in /sys/class/backlight/*/brightness; do
        [ -r "$BL" ] || continue
        VAL=$(cat "$BL" 2>/dev/null || echo 1)
        case "$VAL" in
            ''|*[!0-9]*) ;;
            *)
                if [ "$VAL" -gt 0 ]; then
                    return 0
                fi
                return 1
                ;;
        esac
    done
    if [ -r /sys/class/graphics/fb0/blank ]; then
        BLK=$(cat /sys/class/graphics/fb0/blank 2>/dev/null || echo "")
        if [ -n "$BLK" ]; then
            [ "$BLK" = "0" ] && return 0 || return 1
        fi
    fi
    return 0
}

LAST_STATE=""
while :; do
    if is_screen_on; then
        CUR_STATE="on"
    else
        CUR_STATE="off"
    fi

    if [ "$CUR_STATE" != "$LAST_STATE" ]; then
        if [ "$CUR_STATE" = "on" ]; then
            set_cpu_gov performance
            set_gpu_gov performance ""
        else
            set_cpu_gov powersave
            set_gpu_gov powersave simple_ondemand
        fi
        LAST_STATE="$CUR_STATE"
    elif [ "$CUR_STATE" = "on" ]; then
        CUR_GOV=$(cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor 2>/dev/null || echo "")
        if [ "$CUR_GOV" != "performance" ]; then
            set_cpu_gov performance
            set_gpu_gov performance ""
        fi
    fi
    sleep 2
done
"""


def _add_file(cmds: list[str], vr, rdir: str, name: str, local_file: Path, ctx_file: Path, mode: str) -> None:
    cmds.append(f'cd "{rdir}"')
    if find_ino(vr, f"{rdir}/{name}") is not None:
        cmds.append(f'rm "{name}"')
    cmds.extend([
        f'write "{to_cyg(local_file)}" "{name}"',
        f'sif "{name}" mode {mode}',
        f'sif "{name}" uid 0',
        f'sif "{name}" gid 0',
        f'ea_set -f "{to_cyg(ctx_file)}" "{name}" security.selinux',
    ])


def build_power_opt_vendor_debugfs_cmds(vr, stage: Path) -> list[str]:
    """Build debugfs commands to install standby power governor script and init rc into vendor."""
    stage.mkdir(parents=True, exist_ok=True)
    vendor_ctx = stage / "vendor_file.ctx"
    vendor_ctx.write_bytes(b"u:object_r:vendor_file:s0\x00")
    rc_file = stage / "h700-power-opt.rc"
    rc_file.write_text(POWER_OPT_RC, encoding="utf-8", newline="\n")
    sh_file = stage / "h700-power-governor.sh"
    sh_file.write_text(POWER_GOVERNOR_SH, encoding="utf-8", newline="\n")

    cmds: list[str] = []
    for rdir in ("/etc/init", "/bin"):
        if find_ino(vr, rdir) is None:
            parent, leaf = rdir.rsplit("/", 1)
            cmds.extend([f'cd "{parent or "/"}"', f'mkdir "{leaf}"', f'sif "{leaf}" mode 040755'])

    _add_file(cmds, vr, "/etc/init", "h700-power-opt.rc", rc_file, vendor_ctx, "0100644")
    _add_file(cmds, vr, "/bin", "h700-power-governor.sh", sh_file, vendor_ctx, "0100755")
    return cmds
