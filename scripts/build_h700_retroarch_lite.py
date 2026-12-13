"""为 H700 打包仅含 ARM64 和常用离线资源的 RetroArch G。"""

import argparse
import shutil
import tempfile
import zipfile
from pathlib import Path

from build_share_home_apk import APKSIGNER, KEYSTORE, ZIPALIGN, run
from integrate_freedeck_h700 import RA_APK


EXCLUDED = (
    "META-INF/", "lib/x86_64/", "lib/x86/", "lib/armeabi-v7a/",
    "assets/shaders/", "assets/database/rdb/", "assets/overlays/gamepads/",
)


def build_lite(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as scratch:
        unsigned = Path(scratch) / "unsigned.apk"
        aligned = Path(scratch) / "aligned.apk"
        signed = Path(scratch) / "signed.apk"
        with zipfile.ZipFile(source) as old, zipfile.ZipFile(unsigned, "w") as new:
            for member in old.infolist():
                if member.filename.startswith(EXCLUDED):
                    continue
                with old.open(member) as src, new.open(member, "w") as dst:
                    shutil.copyfileobj(src, dst, length=1024 * 1024)
        run([ZIPALIGN, "-f", "-p", "4", str(unsigned), str(aligned)])
        run([
            "java", "-jar", APKSIGNER, "sign", "--ks", str(KEYSTORE),
            "--ks-key-alias", "androiddebugkey", "--ks-pass", "pass:android",
            "--key-pass", "pass:android", "--out", str(signed), str(aligned),
        ])
        run([ZIPALIGN, "-c", "-p", "4", str(signed)])
        run(["java", "-jar", APKSIGNER, "verify", "--min-sdk-version", "29", str(signed)])
        with zipfile.ZipFile(source) as old, zipfile.ZipFile(signed) as new:
            required = {i.filename: i.CRC for i in old.infolist() if i.filename.startswith(("assets/cores/", "assets/info/", "lib/arm64-v8a/"))}
            assert any(name.endswith(".so") and name.startswith("assets/cores/") for name in required)
            assert all(new.getinfo(name).CRC == crc for name, crc in required.items())
            assert all(not name.startswith(EXCLUDED[1:]) for name in new.namelist())
            assert new.testzip() is None
        signed.replace(destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--source", type=Path, default=RA_APK)
    args = parser.parse_args()
    build_lite(args.source, args.output)
    print(f"{args.output}  {args.output.stat().st_size:,} bytes", flush=True)


if __name__ == "__main__":
    main()
