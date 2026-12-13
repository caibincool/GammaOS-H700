import hashlib
import json
import re
import struct
import subprocess
import sys
from argparse import ArgumentParser
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

ROOT = Path(__file__).resolve().parent
DICT = ROOT / "dictionary"
OWNER_CERT = "925dd1bc3b6bf58f0273c30a6988f604111f6815cd4b8a271bb3770311ad3b1f"


def make_dictionary():
    meta = json.loads((DICT / "upstream.json").read_text(encoding="utf-8"))
    source = (DICT / "pinyin_simp.dict.yaml").read_bytes()
    if hashlib.sha256(source).hexdigest() != meta["dictionary_sha256"]:
        raise ValueError("词库与记录的上游版本不符")
    groups = defaultdict(dict)
    body = source.decode("utf-8").split("...\n", 1)[1]
    for line in body.splitlines():
        if not line or line.startswith("#"):
            continue
        word, pinyin, weight = line.split("\t")
        key = pinyin.replace(" ", "").replace("ü", "v")
        if not re.fullmatch("[a-z]+", key):
            raise ValueError(pinyin)
        bucket = groups[key]
        bucket[word] = max(bucket.get(word, 0), int(weight))
    offsets = [0]
    data = bytearray()
    for key, bucket in sorted(groups.items()):
        ordered = sorted(bucket, key=bucket.get, reverse=True)
        data.extend((key + "\t" + " ".join(ordered)).encode("utf-8"))
        offsets.append(len(data))
    if "你好" not in groups["nihao"] or "星" not in groups["xing"]:
        raise ValueError("缺少必需的测试词条")
    return struct.pack(">II", 0x48505931, len(groups)) + struct.pack(">" + "I" * len(offsets), *offsets) + data


def run(*parts, **kwargs):
    return subprocess.run([str(p) for p in parts], check=True, **kwargs)


def main():
    parser = ArgumentParser()
    parser.add_argument("--android-jar", type=Path, required=True)
    parser.add_argument("--build-tools", type=Path, required=True)
    parser.add_argument("--release-tools", type=Path, required=True)
    args = parser.parse_args()
    platform, sdk = args.android_jar.resolve(), args.build_tools.resolve()
    sys.path.insert(0, str(args.release_tools.resolve()))
    from android_owner import signing_session
    out = ROOT / "build"
    out.mkdir(exist_ok=True)
    apk = out / "H700-Pinyin-Android13.apk"
    signer = sdk / "lib/apksigner.jar"
    with TemporaryDirectory(dir=out) as tmp:
        temp = Path(tmp)
        classes, dex = temp / "classes", temp / "dex"
        classes.mkdir()
        dex.mkdir()
        run("javac", "-encoding", "UTF-8", "-source", "8", "-target", "8", "-classpath", platform,
            "-d", classes, *sorted((ROOT / "src").rglob("*.java")))
        jar = temp / "classes.jar"
        run("jar", "cf", jar, "-C", classes, ".")
        run("java", "-Xmx256m", "-cp", sdk / "lib/d8.jar", "com.android.tools.r8.D8",
            "--release", "--min-api", "33", "--lib", platform, "--output", dex, jar)
        resources, unsigned = temp / "resources.zip", temp / "unsigned.apk"
        run(sdk / "aapt2.exe", "compile", "--dir", ROOT / "res", "-o", resources)
        run(sdk / "aapt2.exe", "link", "--manifest", ROOT / "AndroidManifest.xml", "-I", platform,
            "-o", unsigned, resources)
        with ZipFile(unsigned, "a") as package:
            package.write(dex / "classes.dex", "classes.dex", ZIP_DEFLATED)
            package.writestr("assets/pinyin.bin", make_dictionary(), ZIP_STORED)
            for name in ("LICENSE", "AUTHORS", "upstream.json"):
                package.write(DICT / name, "assets/dictionary/" + name, ZIP_DEFLATED)
        aligned, signed = temp / "aligned.apk", temp / "signed.apk"
        run(sdk / "zipalign.exe", "-p", "-f", "4", unsigned, aligned)
        with signing_session() as (key, env, cert):
            if cert != OWNER_CERT:
                raise ValueError("正式签名不匹配")
            run("java", "-Xmx192m", "-jar", signer, "sign", "--ks", key, "--ks-key-alias", "owner",
                "--ks-pass", "env:H700_OWNER_KS_PASS", "--v1-signing-enabled", "false",
                "--v2-signing-enabled", "true", "--v3-signing-enabled", "true",
                "--v4-signing-enabled", "false", "--out", signed, aligned, env=env)
        run("java", "-Xmx192m", "-jar", signer, "verify", "--min-sdk-version", "33", "--max-sdk-version",
            "33", "--print-certs", signed)
        signed.replace(apk)
    print(apk, hashlib.sha256(apk.read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
