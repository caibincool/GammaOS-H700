"""将已验证的启动脚本接入 RG34XXSP 2GB 的 ES-DE 首启流程。"""
import hashlib
from pathlib import Path


IMAGE = "gammaos-h700-rg34xxsp-2gb.img"
ASSET = Path(__file__).with_name("assets") / "rg34xxsp-2gb-boot-io.sh"
SHA256 = "6b31aca0eb4f68683528905d8cf70ffe551cadf1971de5bdaade206ba5d3ce70"
TARGET = "/data/adb/post-fs-data.d/20-rg34sp-boot-io.sh"
HEADER = "#!/system/bin/sh\n"
MARKER = "# RG34XXSP 2GB 启动调度安装入口"


def installer():
    payload = ASSET.read_text(encoding="utf-8")
    if hashlib.sha256(payload.encode("utf-8")).hexdigest() != SHA256:
        raise ValueError("启动脚本与实卡验证版本不同")
    # 复用脚本的设备判断，排除仅在 Android 启动前才成立的条件。
    checks = payload[payload.index('[ "$(getprop ro.boot.roc_model)'):payload.index('q=/sys/block/')]
    checks = checks.replace('[ "$(getprop sys.boot_completed)" != 1 ] || exit 0\n', '', 1)
    return f"""{MARKER}
(
    target={TARGET}
    [ ! -e "$target" ] && [ ! -L "$target" ] || exit 0
{checks}    [ -d /data/adb/post-fs-data.d ] && [ -x /debug_ramdisk/resetprop ] || exit 1
    tmp=$(mktemp /data/adb/.rg34sp-io.XXXXXX) || exit 1
    trap 'rm -f "$tmp"' EXIT
    cat > "$tmp" <<'RG34SP_BOOT_IO_END'
{payload}RG34SP_BOOT_IO_END
    sha256sum "$tmp" | grep -q '^{SHA256} ' &&
        chown 0:0 "$tmp" && chmod 0755 "$tmp" && restorecon "$tmp" &&
        ln "$tmp" "$target"
) || echo "RG34XXSP 启动优化未安装，下次启动重试" >&2

"""


def configure(text):
    block = installer()
    if TARGET in text or MARKER in text:
        if text.count(TARGET) == text.count(MARKER) == 1 and block in text:
            return text
        raise ValueError("已有不同的 RG34XXSP 启动配置，保留原内容")
    if not text.startswith(HEADER) or "esde_frontend_handoff() {" not in text:
        raise ValueError("缺少 H700 ES-DE 首启入口")
    return HEADER + block + text[len(HEADER):]
