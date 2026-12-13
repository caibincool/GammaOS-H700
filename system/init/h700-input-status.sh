#!/system/bin/sh
# 保存输入设备、Android 映射及两分钟按键事件，不排他抓取设备。
DIR=/data/local/tmp
mkdir -p "$DIR"
umask 077
for name in H700_INPUT_STATUS H700_INPUT_EVENTS; do
    if [ -f "$DIR/$name.log" ]; then
        mv "$DIR/$name.log" "$DIR/$name.previous.log"
    fi
done
{
    date
    getprop init.svc.rgp2xbox
    cat /proc/bus/input/devices
    dumpsys input
    getevent -lp
} > "$DIR/H700_INPUT_STATUS.log" 2>&1
timeout 120 getevent -lt > "$DIR/H700_INPUT_EVENTS.log" 2>&1
sync
