#!/system/bin/sh
# 仅在有足够空间时创建交换文件，优先尝试快速预分配。
h700_enable_swap() (
    set -u
    mb=$1
    # Android mksh 使用有符号 32 位算术，2 GiB 乘法会溢出为负数。
    case "$mb" in
        512) bytes=536870912 ;;
        1024) bytes=1073741824 ;;
        2048) bytes=2147483648 ;;
        *) return 2 ;;
    esac
    swap=/data/swapfile
    [ ! -L "$swap" ] || return 1
    if [ -f "$swap" ]; then
        awk '$1=="/data/swapfile" {found=1} END{exit !found}' /proc/swaps || swapon "$swap"
        return $?
    fi
    [ ! -e "$swap" ] || return 1
    available=$(df -k /data | tail -n 1 | awk '{print $4}')
    [ "$available" -ge "$((mb * 1280))" ] || return 1
    umask 077
    tmp=$(mktemp /data/.h700-swap.XXXXXX) || return 1
    trap 'rm -f "$tmp"' EXIT
    trap 'exit 1' HUP INT TERM
    if fallocate -l "$bytes" "$tmp" && mkswap "$tmp"; then
        mv -n "$tmp" "$swap" && [ ! -e "$tmp" ] || return 1
        swapon "$swap" && return 0
        mv "$swap" "$tmp" || return 1
    fi
    echo "H700 swap: preallocation unavailable, writing ${mb} MiB"
    dd if=/dev/zero of="$tmp" bs=1048576 count="$mb" conv=fsync || return 1
    mkswap "$tmp" && mv -n "$tmp" "$swap" && [ ! -e "$tmp" ] || return 1
    if ! swapon "$swap"; then
        rm -f "$swap"
        return 1
    fi
)
