#!/system/bin/sh
# 仅作用于已验证的 H700 双摇杆 2GB 版，启动后交还调度设置。
export PATH=/system/bin:/system/xbin
umask 077
[ "$(getprop ro.boot.roc_model)" = rg34xxsp ] || exit 0
[ "$(getprop ro.product.device)" = h700 ] || exit 0
[ "$(getprop ro.lineage.version)" = GammaOS_Core_Beta3 ] || exit 0
[ "$(getprop ro.hardware.gralloc)" = freeh700 ] || exit 0
[ "$(getprop ro.build.version.sdk)" = 33 ] || exit 0
[ "$(getprop sys.boot_completed)" != 1 ] || exit 0
read -r label kb unit < /proc/meminfo
[ "$label" = MemTotal: ] && [ "$kb" -ge 1800000 ] && [ "$kb" -lt 2200000 ] || exit 0
q=/sys/block/mmcblk0/queue
read -r ahead < "$q/read_ahead_kb" || exit 0
[ "$ahead" = 128 ] && grep -Fq '[cfq]' "$q/scheduler" || exit 0
grep -qw deadline "$q/scheduler" || exit 0
[ -z "$(getprop debug.renderengine.backend)" ] || exit 0
# 上次未正常启动时保留标记并跳过优化，避免反复重试。
pending=/data/adb/rg34sp-boot-io.pending
mkdir "$pending" || exit 0
# 只选择系统合成器后端，不改模拟器的渲染设置。
/debug_ramdisk/resetprop -n debug.renderengine.backend gles || exit 1
report() {
    cat /proc/uptime "$q/scheduler" "$q/read_ahead_kb"
}
report > /dev/rg34sp-boot-io.log
echo deadline > "$q/scheduler"
echo 32 > "$q/read_ahead_kb"
report >> /dev/rg34sp-boot-io.log
(
    # 限时等待，避免系统未就绪时永久占用后台进程。
    count=0
    while [ "$count" -lt 90 ] && [ "$(getprop sys.boot_completed)" != 1 ]; do
        sleep 1
        count=$((count + 1))
    done
    if [ "$(cat "$q/read_ahead_kb")" = 32 ]; then echo "$ahead" > "$q/read_ahead_kb"; fi
    if grep -Fq '[deadline]' "$q/scheduler"; then echo cfq > "$q/scheduler"; fi
    report >> /dev/rg34sp-boot-io.log
    if [ "$(getprop sys.boot_completed)" = 1 ]; then rmdir "$pending"; fi
) </dev/null >/dev/null 2>&1 &
