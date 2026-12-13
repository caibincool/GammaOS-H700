"""准备 H700 分享版 RetroArch 所需的本地 BIOS 和 ES-DE 街机启动配置。"""

import hashlib
import io
import re
import tarfile
import xml.sax.saxutils as xml_esc
from pathlib import Path


from h700_paths import RESOURCES_DIR

FIRMWARE_ROOT = RESOURCES_DIR / "retroarch" / "system"
FIRMWARE = {
    "scph5500.bin": "8dd7d5296a650fac7319bce665a6a53c",
    "fbneo/neogeo.zip": "67682655fa5fb32831e28429643e26c7",
    "fbneo/pgm.zip": "653e991a39e867354d090c3394157d1c",
}
FIRMWARE_ARCHIVE = "ra-share-firmware.tar.gz"
PGM2_GAMES = {"kov3.zip", "orleg2.zip"}
PGM2_LABEL = "MAME (Arcade)"
FBNEO_PLUS_OLD = "%EXTRA_LIBRETRO%=fbneo_plus_libretro_android.so"
FBNEO_PLUS_CORE = "%EXTRA_LIBRETRO%=/data/data/%ANDROIDPACKAGE%/cores/fbneo_plus_libretro.so"


def build_ra_firmware_archive(path: Path, esde_changes: dict[str, tuple[bytes, bytes]] | None = None) -> None:
    def add(archive: tarfile.TarFile, name: str, data: bytes) -> None:
        entry = tarfile.TarInfo(name)
        entry.size = len(data)
        entry.mode = 0o644
        archive.addfile(entry, io.BytesIO(data))

    with tarfile.open(path, "w:gz") as archive:
        for name, expected_md5 in FIRMWARE.items():
            data = (FIRMWARE_ROOT / name).read_bytes()
            assert hashlib.md5(data).hexdigest() == expected_md5, name
            add(archive, name, data)
        for name, (old, new) in (esde_changes or {}).items():
            if old != new:
                add(archive, f"esde/{name}", new)
                add(archive, f"esde/{name}.sha256", hashlib.sha256(old).hexdigest().encode("ascii") + b"\n")


def patch_esde_arcade_systems(text: str) -> str:
    text = text.replace(FBNEO_PLUS_OLD, FBNEO_PLUS_CORE)
    fbneo = re.search(r"<system>\s*<name>fbneo</name>.*?</system>", text, flags=re.S)
    assert fbneo is not None
    if f'label="{PGM2_LABEL}"' in fbneo[0]:
        return text
    main_command = re.search(r'(?m)^([ \t]*)(<command label="FinalBurn Neo Plus">.*?</command>)(\r?\n)', fbneo[0])
    assert main_command is not None and FBNEO_PLUS_CORE in main_command[2]
    command = main_command[2].replace('label="FinalBurn Neo Plus"', f'label="{PGM2_LABEL}"')
    command = command.replace("/fbneo_plus_libretro.so", "/mamearcade_libretro_android.so")
    pos = fbneo.start() + main_command.end()
    return text[:pos] + main_command[1] + command + main_command[3] + text[pos:]


def patch_esde_arcade_games(text: str) -> str:
    for filename in sorted(PGM2_GAMES):
        pattern = rf"(?m)^([ \t]*)<path>\./{re.escape(filename)}</path>(\r?\n)(.*?</game>)"

        def use_mame(match: re.Match) -> str:
            if "<altemulator>" in match[3]:
                return re.sub(r"<altemulator>.*?</altemulator>", f"<altemulator>{PGM2_LABEL}</altemulator>", match[0], count=1)
            return (f"{match[1]}<path>./{filename}</path>{match[2]}"
                    f"{match[1]}<altemulator>{PGM2_LABEL}</altemulator>{match[2]}{match[3]}")

        text = re.sub(pattern, use_mame, text, count=1, flags=re.S)
    return text


def patch_esde_rom_names(text: str) -> str:
    def use_filename(match: re.Match) -> str:
        game = match[0]
        path = re.search(r"<path>\./([^<]+)</path>", game)
        if not path:
            return game
        title = Path(xml_esc.unescape(path[1])).stem
        if not re.search(r"[\u3400-\u9fff]", title):
            return game
        return re.sub(r"(<name>)[^<]*(</name>)", lambda name: name[1] + xml_esc.escape(title) + name[2], game, count=1)

    return re.sub(r"<game>.*?</game>", use_filename, text, flags=re.S)
