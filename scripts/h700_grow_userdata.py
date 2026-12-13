"""Reliable GPT + ext4 userdata auto-grow integration for H700 boot ramdisk."""
from __future__ import annotations

import hashlib
from pathlib import Path
import re

from h700_paths import RESOURCES_DIR, SYSTEM_DIR

GROW_GPT_BIN = RESOURCES_DIR / "grow" / "h700-grow-gpt"

GROW_USERDATA_SH = """#!/bin/sh
# Before any TF1 partition is mounted. Never formats or migrates a card.
export PATH=/bin:/sbin:/usr/bin:/usr/sbin
export LC_ALL=C
disk=${1:?TF1 device required}
data=${disk}p7
helper=/grow/h700-grow-gpt
GLOG=/tmp/grow-userdata.log
{
    echo "[grow-userdata] start disk=$disk"
    rc=0
    "$helper" --check "$disk" || rc=$?
    echo "[grow-userdata] --check rc=$rc"
    case "$rc" in
        0) ;;
        4)
            rc=0
            "$helper" --apply "$disk" || rc=$?
            echo "[grow-userdata] --apply rc=$rc"
            case "$rc" in
                0) ;;
                4) sync; reboot -f; exit 1 ;;
                *) echo "[grow-userdata] WARN: apply failed rc=$rc, continuing"; exit 0 ;;
            esac
            ;;
        *) echo "[grow-userdata] WARN: check failed rc=$rc, continuing"; exit 0 ;;
    esac
    rc=0
    /grow/free-grow-userdata-gpt --check-volume "$data" || rc=$?
    echo "[grow-userdata] --check-volume rc=$rc"
    case "$rc" in
        0) exit 0 ;;
        4) ;;
        *) echo "[grow-userdata] unknown volume state; skipping expansion"; exit 0 ;;
    esac
    # 已经离线检查过的新镜像走快速检查；有日志或错误时仍由 e2fsck 先处理。
    rc=0
    /grow/e2fsck_static -p "$data" || rc=$?
    echo "[grow-userdata] e2fsck -p rc=$rc"
    case "$rc" in
        0|1) ;;
        2|3) sync; reboot -f; exit 1 ;;
        *) echo "[grow-userdata] WARN: volume needs attention; skipping expansion"; exit 0 ;;
    esac
    # resize2fs 自己检查上次挂载和检查时间，只在其明确要求时才补全盘检查。
    msg=/tmp/grow-resize.log
    if ! /grow/free-resize2fs-static "$data" > "$msg" 2>&1; then
        cat "$msg"
        grep -Fq "Please run 'e2fsck -f $data' first" "$msg" || exit 0
        rc=0
        /grow/e2fsck_static -f -p "$data" || rc=$?
        case "$rc" in
            0|1) ;;
            2|3) sync; reboot -f; exit 1 ;;
            *) echo "[grow-userdata] WARN: full check rc=$rc; skipping expansion"; exit 0 ;;
        esac
        /grow/free-resize2fs-static "$data" || exit 0
    else
        cat "$msg"
    fi
    /grow/free-grow-userdata-gpt --check-volume "$data" || true
    sync
} >"$GLOG" 2>&1
exit 0
"""


def optimize_setup_swap(script: str) -> str:
    """复用交换文件，优先预分配，内核拒绝时写实块。"""
    if '\nh700_enable_swap() (\n' in script:
        helper = (SYSTEM_DIR / "init" / "h700-enable-swap.sh").read_text(encoding="utf-8")
        if script.startswith(helper):
            return script
        # 仅升级已发布的旧函数，保留后面的机型设置。
        end = script.index('\n)\n', script.index('\nh700_enable_swap() (\n')) + 3
        if hashlib.sha256(script[:end].encode('utf-8')).hexdigest() not in (
            'b0cc9294d07795219fec1328af65bf543af283184a138612a395c3c93e4a69a0',
            '73eab4eb5942b71dfd14023c3113cc3b00a9c4bcb9d85ef84d89a335373970a7',
        ):
            raise ValueError('未识别的 H700 交换文件函数')
        return helper + script[end:]
    legacy = '''        if [ "$AVAIL_KB" -ge 786432 ]; then
            dd if=/dev/zero of=/data/swapfile bs=1048576 count=512 &&
                chmod 600 /data/swapfile &&
                mkswap /data/swapfile &&
                swapon /data/swapfile || true
        fi'''
    if legacy in script:
        capacity = '''        SWAP_MB=0
        if [ "$AVAIL_KB" -ge 2621440 ]; then
            SWAP_MB=2048
        elif [ "$AVAIL_KB" -ge 1310720 ]; then
            SWAP_MB=1024
        elif [ "$AVAIL_KB" -ge 786432 ]; then
            SWAP_MB=512
        fi
        if [ "$SWAP_MB" -gt 0 ]; then
            dd if=/dev/zero of=/data/swapfile bs=1048576 count="$SWAP_MB" &&
                chmod 600 /data/swapfile &&
                mkswap /data/swapfile &&
                swapon /data/swapfile || true
        fi'''
        script = script.replace(legacy, capacity, 1)
    writer = 'dd if=/dev/zero of=/data/swapfile bs=1048576 count="$SWAP_MB" &&'
    if writer not in script:
        if 'dd if=/dev/zero of=/data/swapfile' in script:
            raise ValueError("无法识别 H700 交换文件容量策略")
        return add_swap_fallback(script)
    old = '''            dd if=/dev/zero of=/data/swapfile bs=1048576 count="$SWAP_MB" &&
                chmod 600 /data/swapfile &&
                mkswap /data/swapfile &&
                swapon /data/swapfile || true'''
    start = '    if [ ! -f /data/swapfile ]; then\n        AVAIL_KB='
    if script.count(old) != 1 or script.count(start) != 1:
        raise ValueError("H700 交换文件写入代码与预期不符")
    start_safe = '''    if [ ! -e /data/swapfile ] && [ ! -L /data/swapfile ] &&
        [ "$(awk 'END {print NR}' /proc/swaps)" = 1 ]; then
        AVAIL_KB='''
    new = '''            # 新建文件先预分配并写好交换头，再交给内核验证是否可用。
            SWAP_TMP="$STATE/swapfile.preparing"
            rm -f "$SWAP_TMP"
            if (umask 077 && fallocate -l "$((SWAP_MB * 1048576))" "$SWAP_TMP" &&
                mkswap "$SWAP_TMP" && mv -n "$SWAP_TMP" /data/swapfile) && [ ! -e "$SWAP_TMP" ]; then
                if ! swapon /data/swapfile; then
                    # 某些内核拒绝未写入的 ext4 区段，释放本次预留的空间。
                    if awk '$1=="/data/swapfile"{seen=1} END{exit seen || NR<1}' /proc/swaps; then
                        rm -f /data/swapfile
                    fi
                    echo "Optional swap preallocation not accepted; continuing setup"
                fi
            else
                rm -f "$SWAP_TMP"
                echo "Optional swap preallocation unavailable; continuing setup"
            fi'''
    return add_swap_fallback(script.replace(start, start_safe, 1).replace(old, new, 1))


def add_swap_fallback(script: str) -> str:
    start = '            # 新建文件先预分配并写好交换头，再交给内核验证是否可用。'
    end = '                echo "Optional swap preallocation unavailable; continuing setup"\n            fi'
    if end not in script and start not in script:
        return script
    if script.count(start) != 1 or script.count(end) != 1 or not script.startswith('#!/system/bin/sh\n'):
        raise ValueError('无法定位 H700 已发布的交换文件初始化代码')
    left, right = script.index(start), script.index(end) + len(end)
    helper = (Path(__file__).with_name('assets') / 'h700-enable-swap.sh').read_text(encoding='utf-8')
    call = '            h700_enable_swap "$SWAP_MB" || echo "H700 swap activation failed; continuing setup"'
    return script[:left].replace('#!/system/bin/sh\n', helper + '\n', 1) + call + script[right:]


def configure_rg34xxsp_rooted_debugging(script: str) -> str:
    # 保留用户后来修改的开关。ADB 主机仍需通过设备授权。
    path = '/data/adbroot/enabled'
    if path in script:
        return script
    anchors = list(re.finditer(r'(?m)^([ \t]*)settings put global adb_enabled 1(?: 2>/dev/null)? \|\| true\n', script))
    if len(anchors) != 1:
        raise ValueError('无法定位 RG34XXSP 首启调试设置')
    anchor = anchors[0]
    lines = f'''if [ "$(getprop ro.debuggable)" = 1 ] && [ ! -e {path} ]; then
    (umask 077; mkdir -p /data/adbroot && printf 1 > {path} &&
        restorecon /data/adbroot {path}) || echo "Rooted debugging default could not be written"
fi
'''
    return script[:anchor.end()] + ''.join(anchor[1] + line for line in lines.splitlines(keepends=True)) + script[anchor.end():]


def patch_firstboot_io(entries):
    """对已发布 H700 镜像仅修改两个首启脚本，保留每个机型的其他条目。"""
    fixed = []
    replaced = set()
    for name, meta, data in entries:
        if name == "grow/grow-userdata.sh":
            expected = GROW_USERDATA_SH.encode("utf-8")
            if data != expected and hashlib.sha256(data).hexdigest() != (
                "17e0b7183de34e1e3cc9c968622505ba816440a1edfc166ccb13329e956fd406"
            ):
                raise ValueError("目标扩容脚本与已审计的 H700 镜像不符")
            data = expected
            replaced.add(name)
        elif name == "grow/h700-initial-setup.sh":
            data = optimize_setup_swap(data.decode("utf-8")).encode("utf-8")
            replaced.add(name)
        fixed.append((name, meta, data))
    if len(replaced) != 2:
        raise ValueError("H700 镜像缺少首启或扩容脚本")
    return fixed


def apply_grow_userdata_ramdisk(
    entries: list[tuple[str, tuple[int, ...], bytes]],
    *,
    helper_path: Path = GROW_GPT_BIN,
) -> list[tuple[str, tuple[int, ...], bytes]]:
    """Inject h700-grow-gpt and updated grow-userdata.sh into boot ramdisk CPIO entries."""
    assert helper_path.is_file(), f"Missing h700-grow-gpt binary: {helper_path}"
    max_ino = max((meta[0] for _, meta, _ in entries), default=1)
    out: list[tuple[str, tuple[int, ...], bytes]] = []
    replaced_sh = False
    for name, meta, data in entries:
        if name == "grow/h700-grow-gpt":
            continue
        if name == "grow/grow-userdata.sh":
            data = GROW_USERDATA_SH.encode("utf-8")
            replaced_sh = True
        out.append((name, meta, data))
    assert replaced_sh, "Missing grow/grow-userdata.sh in ramdisk"
    max_ino += 1
    helper_bytes = helper_path.read_bytes()
    out.append((
        "grow/h700-grow-gpt",
        (max_ino, 0o100755, 0, 0, 1, 0, len(helper_bytes), 0, 0, 0, 0, 0, 0),
        helper_bytes,
    ))
    return out
