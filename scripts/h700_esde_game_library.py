"""补全 H700 整合模拟器的前端入口、Wii 目录和已有 ROM 的只读目录授权。"""
import re
from xml.etree import ElementTree as ET

from h700_wii_frontend import wii_xml


MEDIA = "/media/0"
SYSTEMS = MEDIA + "/ES-DE/custom_systems/"
APPDIR = MEDIA + "/ROMs/androidapps/"
GAMELIST = MEDIA + "/ES-DE/gamelists/androidapps/gamelist.xml"
DOLPHIN_INI = MEDIA + "/Android/data/org.dolphinemu.mmjr/files/Config/Dolphin.ini"
GRANTS = "/system/urigrants.xml"
PACKAGES = {"wii": "org.dolphinemu.mmjr", "switch": "dev.legacy.eden_emulator",
            "ps2": "com.armsx2.nightly", "psp": "org.ppsspp.ppsspp"}
SYSTEM_APKS = {"wii": "H700Dolphin", "switch": "H700Eden", "ps2": "H700ARMSX2", "psp": "H700PPSSPP"}
APPS = {"Dolphin.app": ("wii", "Dolphin MMJR2 (NGC/Wii模拟器)"),
        "Eden.app": ("switch", "Eden (Switch模拟器)")}


def tree_uri(platform):
    return "content://com.android.externalstorage.documents/tree/primary%3AROMs%2F" + platform


def add_dolphin_directory(text, directory=None):
    if directory is None:
        directory = tree_uri("wii")
    nl = "\r\n" if "\r\n" in text else "\n"
    section = re.search(r"(?im)^\[General\][^\S\r\n]*\r?\n([\s\S]*?)(?=^\[|\Z)", text)
    if section is None:
        return text.rstrip("\r\n") + nl + "[General]" + nl + "ISOPaths = 1" + nl + "ISOPath0 = " + directory + nl
    body = section[1]
    numbered = dict((int(m[1]), m[2].strip()) for m in re.finditer(r"(?im)^\s*ISOPath(\d+)\s*=([^\r\n]*)", body))
    count_key = re.compile(r"(?im)^([ \t]*ISOPaths[ \t]*=[ \t]*)(\d+)(?=[ \t]*\r?$)")
    number = count_key.search(body)
    count = int(number[2]) if number else 0
    # 保留已有目录以及用户的索引，避免路径被计数键遮住。
    for i, value in numbered.items():
        if value == directory and i < count:
            return text
    idx = next((i for i, v in numbered.items() if v == directory), None)
    if idx is None:
        idx = max(count, max(numbered, default=-1) + 1)
        body = f"ISOPath{idx} = {directory}{nl}" + body
    count = max(count, idx + 1)
    if number:
        body = count_key.sub(lambda m: m[1] + str(count), body, count=1)
    else:
        body = f"ISOPaths = {count}{nl}" + body
    return text[:section.start(1)] + body + text[section.end(1):]


def add_app_rows(text, selected):
    fragment = re.search(r"<gameList\b[^>]*>.*?</gameList>", text, re.S)
    if fragment is None:
        raise ValueError("安卓应用游戏列表缺少 gameList")
    names = {n.text.removeprefix("./") for n in ET.fromstring(fragment[0]).findall("game/path") if n.text}
    nl = "\r\n" if "\r\n" in text else "\n"
    rows = []
    for name, (platform, label) in APPS.items():
        if platform in selected and name not in names:
            rows += ["  <game>", f"    <path>./{name}</path>", f"    <name>{label}</name>", "  </game>"]
    if not rows:
        return text
    pos = fragment.end() - len("</gameList>")
    return text[:pos] + nl.join(rows) + nl + text[pos:]


def add_read_grants(data, platforms):
    # 遇到现有二进制授权表必须先经 Android abx2xml 转换，以免覆盖其它应用的授权。
    if data and data.startswith(b"ABX"):
        raise ValueError("已有 ABX 授权表，需先执行 abx2xml 并保留现有授权")
    text = data.decode("utf-8") if data else '<?xml version="1.0" encoding="utf-8"?>\n<uri-grants>\n</uri-grants>\n'
    root = ET.fromstring(text)
    if root.tag != "uri-grants":
        raise ValueError("授权表类型不符")
    entries = []
    for plat in platforms:
        package = PACKAGES[plat]
        uri = tree_uri(plat)
        existing = [e for e in root.findall("uri-grant") if e.get("targetPkg") == package
                    and e.get("uri") == uri and e.get("targetUserId", e.get("userHandle", "0")) == "0"
                    and e.get("prefix") == "true" and int(e.get("modeFlags", "0")) & 1]
        if not existing:
            entry = ET.Element("uri-grant", sourceUserId="0", targetUserId="0",
                               sourcePkg="com.android.externalstorage", targetPkg=package,
                               uri=uri, prefix="true", modeFlags="1")
            entries.append("  " + ET.tostring(entry, encoding="unicode"))
    if not entries:
        return data
    nl = "\r\n" if "\r\n" in text else "\n"
    if "</uri-grants>" not in text:
        text = re.sub(r"<uri-grants\s*/>", "<uri-grants>" + nl + "</uri-grants>", text, count=1)
    p = text.index("</uri-grants>")
    return (text[:p] + nl.join(entries) + nl + text[p:]).encode("utf-8")


def library_updates(read, platforms, esde_apk):
    """read(path) 返回原始字节或 None；仅返回有变化的文件。"""
    changes = {}
    def update(path, transform):
        data = read(path)
        if data is None:
            raise FileNotFoundError(path)
        result = transform(data.decode("utf-8")).encode("utf-8")
        if result != data:
            changes[path] = result
    if "wii" in platforms:
        for name in ("es_find_rules.xml", "es_systems.xml"):
            update(SYSTEMS + name, lambda value: wii_xml(value, name, esde_apk))
        update(DOLPHIN_INI, add_dolphin_directory)
    for name, (plat, _) in APPS.items():
        if plat in platforms and read(APPDIR + name) is None:
            changes[APPDIR + name] = (PACKAGES[plat] + "\n").encode("utf-8")
    update(GAMELIST, lambda text: add_app_rows(text, platforms))
    old = read(GRANTS)
    new = add_read_grants(old, platforms)
    if new != old:
        changes[GRANTS] = new
    return changes


def grant_commands(reader, current, folder, platforms):
    import build_h700_share_image as b

    if not platforms:
        return []
    data = add_read_grants(current, platforms)
    if data == current:
        return []
    local = folder / "emulator-urigrants.xml"
    local.write_bytes(data)
    context = folder / "emulator-urigrants.context"
    context.write_bytes(b"u:object_r:system_data_file:s0\x00")
    label = b.to_cyg(context)
    commands = []
    if not reader.lookup("/system"):
        commands += ['cd "/"', 'mkdir "system"', 'sif "system" mode 040775', 'sif "system" uid 1000',
                     'sif "system" gid 1000', f'ea_set -f "{label}" "system" security.selinux']
    commands.append('cd "/system"')
    if reader.lookup(GRANTS):
        commands.append('rm "urigrants.xml"')
    return commands + [f'write "{b.to_cyg(local)}" "urigrants.xml"', 'sif "urigrants.xml" mode 0100600',
                       'sif "urigrants.xml" uid 1000', 'sif "urigrants.xml" gid 1000',
                       f'ea_set -f "{label}" "urigrants.xml" security.selinux']


def reconcile_staged_userdata(source, userdata, folder, esde_apk):
    import build_h700_share_image as b
    from h700_share_extras import build_sd_debugfs_commands

    with source.open("rb") as image, userdata.open("rb") as data:
        system = b.reader_class()(image, b.find_sys_offset(source))
        user = b.reader_class()(data, 0)
        # PackageManager 读取持久授权时只认识已扫描的系统应用。
        platforms = [p for p, app in SYSTEM_APKS.items() if system.lookup(f"/system/app/{app}/base.apk")
                     and (inode := user.lookup(f"/media/0/ROMs/{p}"))
                     and any(kind == 1 for _, _, kind in user.list_dir(inode))]
        if not platforms:
            return
        def read(path):
            inode = user.lookup(path)
            return b.read_ext4_file(data, 0, user, inode) if inode else None

        changes = library_updates(read, platforms, esde_apk)
        if not changes:
            return
        stage = folder / "emulator-library"
        stage.mkdir(exist_ok=True)
        grants = grant_commands(user, read(GRANTS), stage, platforms) if GRANTS in changes else []
    files = []
    for index, (path, payload) in enumerate(changes.items()):
        if path != GRANTS:
            local = stage / f"media-{index}"
            local.write_bytes(payload)
            files.append((local, path))
    context = stage / "media.context"
    context.write_bytes(b"u:object_r:media_rw_data_file:s0\x00")
    commands = build_sd_debugfs_commands(userdata, files, context) + grants
    batch = stage / "library.debugfs"
    batch.write_text("\n".join(commands) + "\n", encoding="utf-8", newline="\n")
    b.run_tool([b.DEBUGFS, "-w", "-f", b.to_cyg(batch), b.to_cyg(userdata)])
    with userdata.open("rb") as data:
        user = b.reader_class()(data, 0)
        for path, payload in changes.items():
            inode = user.lookup(path)
            if not inode or b.read_ext4_file(data, 0, user, inode) != payload:
                raise ValueError(f"模拟器目录配置回读不一致 {path}")
