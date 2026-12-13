"""从 FreeOS 通用底座复用 H700 摇杆驱动，并生成分享版输入预设。"""

import hashlib
import io
import re
import struct
import tarfile
import zlib
from functools import lru_cache
from pathlib import Path


from h700_paths import RESOURCES_DIR

FREEOS_UNIVERSAL = RESOURCES_DIR / "images" / "FreeOS-H700-Universal.img"
MODULE_PATH = "/modules/h700_stick_axes.ko"
MODULE_SHA = "0c80d226a0be754997e987234e61032620448246bec467611b0a6506c0c964e0"
INPUT_HELPER = "grow/h700-optional-axes.sh"
STICKS = {"rg34xxsp": 2, "rg35xxh": 2, "rg40xxh": 2, "rg40xxv": 1, "rgcubexx": 2, "rg35xxpro": 2}
PSP_PRESET = "ppsspp-share-input.tar.xz"
ESDE_SETTINGS = "esde-share-settings.xml"
ESDE_SORTING = "esde-systems-sorting-share.xml"
PPSSPP_SYSTEM_ARCHIVE = "/system/etc/ppsspp.tar.xz"
PRESET_SYS_OFF = 222298112


def profile_for(image_name):
    model = image_name.removeprefix("GammaOS-H700-").removesuffix(".img").removesuffix("-2GB")
    return model if model in STICKS else None


@lru_cache(maxsize=1)
def native_input():
    # 延迟导入，复用分享版已有的 GPT、ext4 和 Android boot 解析器。
    import build_h700_share_image as m

    with FREEOS_UNIVERSAL.open("rb") as f:
        parts = {part["name"]: part for part in m.check_gpt(f)["partitions"]}
        offset = parts["vendor"]["offset"]
        reader = m.reader_class()(f, offset)
        module = m.read_ext4_file(f, offset, reader, m.find_ino(reader, MODULE_PATH))
        f.seek(parts["boot"]["offset"])
        boot = m.d2.parse_boot_v2(f.read(m.BOOT_SIZE))
        entries = m.d2.unpack_cpio_newc(zlib.decompress(boot["ramdisk_gz"], 31))
    assert hashlib.sha256(module).hexdigest() == MODULE_SHA
    helper = next(data for name, _, data in entries if name == INPUT_HELPER)
    # 只复用在 Android 启动前运行的输入段，交换分区沿用 GammaOS 配置。
    _, loader = helper.split(b"# Nonfatal pre-Android input add-on", 1)
    loader = b"#!/bin/sh\n# Nonfatal pre-Android input add-on" + loader
    assert MODULE_SHA.encode("ascii") in loader
    assert b"androidboot.roc_model=" in loader and b"androidboot.roc_sticks=" in loader
    # 原模块要求 ADC_CTRL[9:8] 回读为 2，但在 RG35XX H 的 H700 ADC
    # 上这两位回读为零。实机确认 ADC_EN、通道、时钟及采样均正常。
    # RG35XX H 保持原按键驱动对 PE8/PE9 的所有权。U-Boot 可传入另一份
    # 设备树，ADC 节点 status=okay 不代表已有驱动。加载前检查实际绑定。
    edits = {
        0x468: (0x52806002, 0x52800002),
        0x474: (0x52804003, 0x52800003),
        0x590: (0x540000A0, 0x14000005),
        0x1738: (0x54000101, 0xD503201F),
        0x1F24: (3, 0),
    }
    revised = bytearray(module)
    for offset, (previous, replacement) in edits.items():
        assert struct.unpack_from("<I", revised, offset)[0] == previous
        struct.pack_into("<I", revised, offset, replacement)
    digest = hashlib.sha256(revised).hexdigest()
    loader = loader.replace(MODULE_SHA.encode("ascii"), digest.encode("ascii"), 1)
    anchor = b'if "$busybox" insmod "$module" "profile=$model"; then'
    assert loader.count(anchor) == 1
    guard = b'''# The accepted kernel builds have no GPADC platform driver. Check for a live owner too.
if [ ! -d /sys/bus/platform/devices ] || [ -L /sys/bus/platform/devices/5070000.gpadc/driver ]; then
    echo "[h700-input] model=$model ADC already owned; retaining base controller"
    exit 0
fi
'''
    loader = loader.replace(anchor, guard + anchor, 1)
    return bytes(revised), loader, boot["kernel"]


def permissive_cmdline(cmdline):
    args = []
    for arg in cmdline.split():
        if arg == "enforcing=1":
            args.append("enforcing=0")
        elif arg == "androidboot.selinux=enforcing":
            args.append("androidboot.selinux=permissive")
        else:
            args.append(arg)
    return " ".join(args)


def input_cmdline(parsed, model):
    _, _, reference = native_input()
    kernel = parsed["kernel"]
    # 仅接受通用底座和 RG35XX H 实测底座的内核，后者只在已核对区段有差异。
    unchanged = kernel[:0x3A2B50] == reference[:0x3A2B50] and kernel[0x3A44D4:] == reference[0x3A44D4:]
    if not unchanged or b"sunxi_gpadc_probe\0" in kernel:
        raise ValueError(f"{model} 的内核与 FreeOS 摇杆模块底座不匹配")
    args = [arg for arg in permissive_cmdline(parsed["cmdline"]).split()
            if not arg.startswith(("androidboot.roc_model=", "androidboot.roc_sticks="))]
    args += [f"androidboot.roc_model={model}", f"androidboot.roc_sticks={STICKS[model]}"]
    return " ".join(args)


def apply_native_input(parsed, entries, profile):
    """替换两种 H700 整合模式共用的早期输入加载入口。"""
    if not profile:
        return permissive_cmdline(parsed["cmdline"]), entries
    cmdline = input_cmdline(parsed, profile)
    _, loader, _ = native_input()
    assert sum(name == INPUT_HELPER for name, _, _ in entries) == 1
    assert any(name == "init" and INPUT_HELPER.encode("ascii") in data for name, _, data in entries)
    return cmdline, [(name, meta, loader if name == INPUT_HELPER else data) for name, meta, data in entries]


def esde_settings(text):
    newline = "\r\n" if "\r\n" in text else "\n"
    for kind, key, value in (("bool", "InputTouchOverlay", "false"), ("string", "SystemsSorting", "default"), ("string", "ThemeVariant", "gamelist-metadata-off-boxart")):
        line = f'<{kind} name="{key}" value="{value}" />'
        text, count = re.subn(rf'<{kind}\s+name="{key}"\s+value="[^"]*"\s*/>', line, text)
        if not count:
            text += ("" if text.endswith("\n") else newline) + line + newline
    return text


def esde_sorting(text):
    newline = "\r\n" if "\r\n" in text else "\n"
    entry = ("    <system>", "        <name>androidapps</name>", "        <systemsortname>zzzzzz</systemsortname>", "    </system>")
    existing = re.search(r"<system>\s*<name>androidapps</name>.*?</system>", text, re.DOTALL)
    if existing:
        return text[:existing.start()] + newline.join(entry).lstrip() + text[existing.end():]
    if not text:
        text = '<?xml version="1.0"?>\n<systemList>\n</systemList>\n'
    assert text.count("</systemList>") == 1
    return text.replace("</systemList>", newline.join((*entry, "</systemList>")), 1)


def set_ini(text, section, values):
    newline = "\r\n" if "\r\n" in text else "\n"
    header = re.search(rf"^\[{re.escape(section)}\][^\S\n]*\n", text, re.MULTILINE)
    if not header:
        text += ("" if text.endswith("\n") else newline) + f"[{section}]{newline}"
        start, end = len(text), len(text)
    else:
        start = header.end()
        next_section = re.search(r"^\[", text[start:], re.MULTILINE)
        end = start + next_section.start() if next_section else len(text)
    body = text[start:end]
    for key, value in values.items():
        line = f"{key} = {value}{newline}"
        body, count = re.subn(rf"^{re.escape(key)}[ \t]*=[^\n]*(?:\n|$)", line, body, flags=re.MULTILINE)
        if not count:
            body += ("" if not body or body.endswith("\n") else newline) + line
    return text[:start] + body + text[end:]


def ppsspp_settings(text, *, with_games):
    # H700 通用预设以低分辨率和兼容渲染为主，允许繁重场景最多跳一帧，并跳过 GPU 回读与高开销深度/曲线。
    text = set_ini(text, "General", {"Enable Logging": "False"})
    text = set_ini(text, "Graphics", {
        "GraphicsBackend": "0 (OPENGL)",
        "InternalResolution": "1",
        "HighQualityDepth": "0",
        "FrameSkip": "1",
        "FrameSkipType": "0",
        "AutoFrameSkip": "True",
        "VSync": "False",
        "SustainedPerformanceMode": "True",
        "HardwareTransform": "True",
        "SoftwareSkinning": "True",
        "SoftwareRenderer": "False",
        "SplineBezierQuality": "0",
        "HardwareTessellation": "False",
        "SkipBufferEffects": "False",
        "SkipGPUReadbackMode": "1",
        "TexScalingLevel": "1",
        "ReplaceTextures": "False",
        "SaveNewTextures": "False",
        "TextureShader": "Off",
        "AnisotropyLevel": "0",
        "MultiSampleLevel": "0",
    })
    text = set_ini(text, "CPU", {"CPUSpeed": "0"})
    text = set_ini(text, "Control", {"ShowTouchControls": "False"})
    text = set_ini(text, "SystemParam", {"ButtonPreference": "0"})
    text = set_ini(text, "Achievements", {"AchievementsEnable": "False"})
    if with_games:
        text = set_ini(text, "General", {"CurrentDirectory": "/storage/emulated/0/ROMs/psp"})
    return text


def ppsspp_preset(image, destination, *, with_games=None):
    import build_h700_share_image as m

    with image.open("rb") as f:
        reader = m.reader_class()(f, PRESET_SYS_OFF)
        data = m.read_ext4_file(f, PRESET_SYS_OFF, reader, m.find_ino(reader, PPSSPP_SYSTEM_ARCHIVE))
        if with_games is None:
            user = m.reader_class()(f, m.UD_OFF)
            psp = m.find_ino(user, "/media/0/ROMs/psp")
            with_games = psp is not None and any(name.lower().endswith((".iso", ".cso", ".chd", ".pbp"))
                                                 for name, _, _ in user.list_dir(psp))
    # 输入码 = 4000 + 2 × Android 轴号 + 负方向标志。保留原有十字键和快捷键。
    mapping = {
        "Circle": "10-96", "Cross": "10-97", "Square": "10-99", "Triangle": "10-100",
        "An.Up": "10-4003", "An.Down": "10-4002", "An.Left": "10-4001", "An.Right": "10-4000",
        "RightAn.Up": "10-4029", "RightAn.Down": "10-4028",
        "RightAn.Left": "10-4023", "RightAn.Right": "10-4022",
    }
    ini = "sdcard/PSP/SYSTEM/ppsspp.ini"
    controls = "sdcard/PSP/SYSTEM/controls.ini"
    with tarfile.open(fileobj=io.BytesIO(data)) as original, tarfile.open(destination, "w:xz") as out:
        for name in (ini, controls):
            raw = original.extractfile(name).read()
            bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
            text = raw[len(bom):].decode("utf-8")
            if name == ini:
                text = ppsspp_settings(text, with_games=with_games)
            else:
                text = set_ini(text, "ControlMapping", mapping)
            patched = bom + text.encode("utf-8")
            entry = original.getmember(name)
            entry.size = len(patched)
            out.addfile(entry, io.BytesIO(patched))


def configure_first_boot(text):
    text = configure_ppsspp_first_boot(text)
    if "share_esde_defaults()" in text:
        return text
    function = r'''
share_esde_defaults() {
    [ ! -f "$STATE/esde_share_defaults.done" ] || return 0
    ES_PKG=org.es_de.frontend
    ES_DATA="/data/user/0/$ES_PKG"
    ES_FILES="$ES_DATA/files/datastore"
    ES_TMP="$STAGE/share-esde"
    [ -d "$ES_DATA" ] || return 1
    [ -d /storage/emulated/0/ROMs ] && [ -d /storage/emulated/0/ES-DE/settings ] || return 1
    appops set --user 0 "$ES_PKG" MANAGE_EXTERNAL_STORAGE allow || return 1
    am force-stop --user 0 "$ES_PKG" || return 1
    if [ -f "$STATE/fresh.$ES_PKG" ] || [ ! -s "$ES_FILES/settings.preferences_pb" ]; then
        mkdir -p "$ES_TMP" "$ES_FILES" || return 1
        tar -xzf "$PRE/esde-appdata.tar.gz" -C "$ES_TMP" || return 1
        ES_OWNER=$(stat -c '%u:%g' "$ES_DATA") || return 1
        cp -f "$ES_TMP/data/data/$ES_PKG/files/datastore/settings.preferences_pb" "$ES_FILES/settings.preferences_pb" || return 1
        chown -R "$ES_OWNER" "$ES_DATA/files" || return 1
        chmod 600 "$ES_FILES/settings.preferences_pb" || return 1
        restorecon -RF "$ES_DATA/files" || return 1
    fi
    if [ -r "$PRE/esde-share-settings.xml" ]; then
        # 镜像中的 XML 已保留每款机型原有设置，只改虚拟按键开关。
        cat "$PRE/esde-share-settings.xml" > /storage/emulated/0/ES-DE/settings/es_settings.xml || return 1
    fi
    if [ -r "$PRE/esde-systems-sorting-share.xml" ]; then
        ES_CUSTOM=/storage/emulated/0/ES-DE/custom_systems
        mkdir -p "$ES_CUSTOM" || return 1
        cat "$PRE/esde-systems-sorting-share.xml" > "$ES_CUSTOM/es_systems_sorting.xml" || return 1
    fi
    touch "$STATE/esde_share_defaults.done"
}
'''
    early = re.search(r'^if \[ -f "\$STATE/complete" \] && verify_packages[^\n]*; then\n', text, re.MULTILINE)
    assert early
    text = text[:early.start()] + function + early[0] + "    share_esde_defaults || true\n" + text[early.end():]
    end = "cmd package set-home-activity --user 0 org.es_de.frontend/.MainActivityHomeApp || fail"
    assert text.count(end) == 1
    return text.replace(end, "share_esde_defaults || fail 'Unable to prepare ES-DE defaults'\n" + end, 1)


def configure_ppsspp_first_boot(text):
    psp = "merge_config org.ppsspp.ppsspp /system/etc/ppsspp.tar.xz"
    if "ppsspp_share_input.done" in text or "/system/etc/h700-release/config/apply.sh" in text or psp not in text:
        return text
    replacement = '''if [ -r "$PRE/ppsspp-share-input.tar.xz" ] && [ ! -f "$STATE/ppsspp_share_input.done" ]; then
    PSP_TEMP="$STAGE/share-ppsspp"
    PSP_CONFIG=/data/media/0/PSP/SYSTEM
    mkdir -p "$PSP_TEMP" "$PSP_CONFIG" || fail 'Unable to prepare PPSSPP input directory'
    tar -xJf "$PRE/ppsspp-share-input.tar.xz" -C "$PSP_TEMP" || fail 'PPSSPP share input preset failed'
    for PSP_INI in ppsspp.ini controls.ini; do
        cp -f "$PSP_TEMP/sdcard/PSP/SYSTEM/$PSP_INI" "$PSP_CONFIG/$PSP_INI" || fail 'Unable to seed PPSSPP input'
        chown 1023:1023 "$PSP_CONFIG/$PSP_INI" || fail 'Unable to set PPSSPP input owner'
    done
    chown 1023:1023 /data/media/0/PSP "$PSP_CONFIG" || fail 'Unable to set PPSSPP directory owner'
    restorecon -RF "$PSP_CONFIG" || true
    touch "$STATE/ppsspp_share_input.done"
fi
''' + psp
    assert text.count(psp) == 1
    return text.replace(psp, replacement, 1)
