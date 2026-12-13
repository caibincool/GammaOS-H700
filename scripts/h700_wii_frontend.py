"""为已预装 MMJR2 的 H700 镜像补齐 ES-DE Wii 路由。"""
import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile


LABEL = "Dolphin MMJR2 (Standalone)"
ACTIVITY = "org.dolphinemu.mmjr/org.dolphinemu.dolphinemu.ui.main.MainActivity"
COMMAND = "%EMULATOR_DOLPHIN-MMJR2% %ACTION%=android.intent.action.VIEW %EXTRA_AutoStartFile%=%ROMSAF%"


def wii_xml(text, filename, esde_apk):
    rules = filename == "es_find_rules.xml"
    if rules:
        # MMJR2 只导出主 Activity，旧规则还在 Dolphin 的备用选择中引用了内部 Activity。
        text = text.replace("<entry>org.dolphinemu.mmjr/org.dolphinemu.dolphinemu.activities.EmulationActivity</entry>",
                            "<entry>" + ACTIVITY + "</entry>")
    root = ET.fromstring(text)
    tag = "emulator" if rules else "system"
    query = "emulator[@name='DOLPHIN-MMJR2']" if rules else "system[name='wii']"
    existing = root.find(query)
    if existing is None:
        with ZipFile(esde_apk) as apk:
            item = ET.fromstring(apk.read("assets/systems/android/"+filename)).find(query)
        if item is None:
            raise ValueError("ES-DE APK 缺少 Wii 的默认模拟器定义")
    else:
        item = existing
    if rules:
        rule = item.find("rule[@type='androidpackage']")
        if rule is None:
            rule = ET.SubElement(item, "rule", type="androidpackage")
        first = rule.find("entry")
        if existing is not None and first is not None and first.text == ACTIVITY:
            return text
        for entry in list(rule.findall("entry")):
            if entry.text == ACTIVITY:
                rule.remove(entry)
        entry = ET.Element("entry")
        entry.text = ACTIVITY
        rule.insert(0, entry)
    else:
        cmd = item.find(f"command[@label='{LABEL}']")
        if cmd is not None and existing is not None and cmd.text == COMMAND:
            return text
        if cmd is None:
            cmd = ET.SubElement(item, "command", label=LABEL)
        cmd.text = COMMAND
        # 新建的 Wii 定义优先本机型模拟器；现有自定义定义保留命令顺序。
        if existing is None:
            item.remove(cmd)
            pos = next((i for i, child in enumerate(item) if child.tag == "command"), len(item))
            item.insert(pos, cmd)
    ET.indent(item, space="    ", level=1)
    fragment = ET.tostring(item, encoding="unicode").rstrip()
    newline = "\r\n" if "\r\n" in text else "\n"
    fragment = fragment.replace("\n", newline)
    if existing is None:
        offset = text.rindex("</"+root.tag+">")
        return text[:offset]+"    "+fragment+newline+text[offset:]
    # 只更新选中的 Wii 节点，其他平台、注释与文件换行保留。
    for match in re.finditer(rf"<{tag}\b[^>]*>.*?</{tag}>", text, re.S):
        original = ET.fromstring(match[0])
        if ((rules and original.get("name") == "DOLPHIN-MMJR2")
                or (not rules and original.findtext("name") == "wii")):
            return text[:match.start()]+fragment+text[match.end():]
    raise ValueError("无法定位需要更新的 Wii XML 节点")


def retain_wii_choices(generated, original):
    # ES-DE 可把系统选择保存为第二个顶层节点，并在 game 下另存单个游戏的选择。
    if not re.search(r"<(?:altemulator|alternativeemulator)\b", original, re.I):
        return generated
    source = ET.fromstring("<root>"+re.sub(r"<\?xml[^>]*\?>", "", original)+"</root>")
    choices = {g.findtext("path"): g.find("altemulator") for g in source.findall("gameList/game")}
    output = ET.fromstring(generated)
    for game in output.findall("game"):
        old = choices.get(game.findtext("path"))
        if old is not None:
            game.append(old)
    for parent in (source, source.find("gameList")):
        if parent is None:
            continue
        for node in list(parent):
            if node.tag.lower() == "alternativeemulator":
                if parent is source:
                    return ('<?xml version="1.0"?>\n'+ET.tostring(output, encoding="unicode").strip()+
                            "\n"+ET.tostring(node, encoding="unicode").strip()+"\n")
                output.insert(0, node)
    return '<?xml version="1.0"?>\n'+ET.tostring(output, encoding="unicode").strip()+"\n"
