"""按机型生成完整修复镜像，保留原镜像，并回读验证各分区及校验和。"""
import argparse
import ctypes
import datetime
import hashlib
import json
import msvcrt
import os
from pathlib import Path
import subprocess

import build_h700_gammaos as build
from deploy_h700_bootfix import check_gpt, reader_class
from fix_h700_android13_boot import components
from prepare_h700_init_diagnostic import unpack

ROOT = Path(__file__).resolve().parents[1]
RELEASE = "20261116"
WORK = ROOT / "repair-work/h700-repaired-images"
REPORT = ROOT / f"H700-REPAIRED-IMAGES-{RELEASE}.manifest.json"
PRIMARY = ROOT / "output/GammaOS-H700-rg34xxsp-2GB-fixed-20261115_exp.img"
PRIMARY_BOOT = "6722716c497b38986f6729b158d27ff7a40747ef4ca8ff14bc8645a89b632d01"
VENDOR_MANIFEST = "da7a51995db0e14316f6f86db8bc381e78351566e9b861e7524061c321666b4d"
ZERO = bytes(build.CHUNK)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def save_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def sparse_file(handle):
    # NTFS 稀疏文件仍是完整原始镜像，未分配区读取结果为零，可正常烧录。
    api = ctypes.WinDLL("kernel32", use_last_error=True)
    ioctl = api.DeviceIoControl
    ioctl.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_ulong,
                      ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong), ctypes.c_void_p]
    ioctl.restype = ctypes.c_int
    returned = ctypes.c_ulong()
    if not ioctl(msvcrt.get_osfhandle(handle.fileno()), 0x900C4, None, 0, None, 0,
                 ctypes.byref(returned), None):
        raise ctypes.WinError(ctypes.get_last_error())


def write_block(handle, data, digest):
    digest.update(data)
    if data == ZERO[:len(data)]:
        handle.seek(len(data), os.SEEK_CUR)
    else:
        assert handle.write(data) == len(data)


def copy_part(source, target, offset, size, digest):
    source.seek(offset)
    remaining = size
    while remaining:
        data = source.read(min(build.CHUNK, remaining))
        if not data:
            raise EOFError(f"Unexpected EOF: {source.name}")
        write_block(target, data, digest)
        remaining -= len(data)


def inspect_model(model, base):
    with base.open("rb") as handle:
        gpt = check_gpt(handle)
        handle.seek(build.P4_OFF)
        original = handle.read(build.P4_SIZE)
        patched = build.patch_p4_boot(original)
        before, after = components(original)[1], components(patched)[1]
        assert before[0] == after[0] and before[2:] == after[2:]
        entries = {name: data for _, name, data in unpack(after[1])}
        init = entries[b"init\0"]
        for required in (b"ro.hardware.gralloc=freeh700", b"ro.sf.lcd_density=120",
                         b"second_stage_resources/system/etc/ramdisk/build.prop",
                         b"h700-initial-setup"):
            assert required in init, (model, required)
        assert b"ANDROID_FILE__dev_kmsg" not in init and b"exec 6" not in init
        assert b'mkdir -p "$root/dev/selinux"' in entries[b"grow/prepare-android-dev-bootfix1.sh\0"]
        assert b"key 304 DPAD_CENTER" in entries[b"grow/h700-ANBERNIC.kl\0"]
        for name in ("h700-initial-setup.rc", "h700-initial-setup.sh", "h700-native-input.rc"):
            assert entries[("grow/" + name).encode() + b"\0"] == (ROOT / "scripts/assets" / name).read_bytes()
        rd = reader_class()(handle, build.P5_OFF)
        assets = {}
        names = ["/default.prop", "/system/bin/free-power-release", "/system/usr/keylayout/ANBERNIC-keys.kl"]
        names += ["/system/etc/init/" + name for name in build.FREEOS_INIT_RCS]
        for name in names:
            inode = rd.lookup(name)
            assert inode, (base, name)
            assets[name] = sha(rd.read_file(inode))
        vendor = reader_class()(handle, 0x20D400000)
        manifest = vendor.read_file(vendor.lookup("/etc/vintf/manifest.xml"))
        assert sha(manifest) == VENDOR_MANIFEST, "不同 vendor 清单需单独适配，不能覆盖"
        boot_path = WORK / (model + ".boot.bin")
        boot_path.write_bytes(patched)
        init_path = WORK / (model + ".init.sh")
        init_path.write_bytes(init)
        build.run_tool([str(build.CYG_BIN / "bash.exe"), "-n", build.to_cyg(init_path)])
    return {"model": model, "base": str(base), "size": base.stat().st_size,
            "base_boot_sha256": sha(original), "boot_sha256": sha(patched),
            "kernel_sha256": sha(before[0]), "dtb_sha256": sha(before[3]),
            "base_cmdline": original[64:576].split(b"\0", 1)[0].decode("ascii"),
            "patched_cmdline": patched[64:576].split(b"\0", 1)[0].decode("ascii"),
            "gpt": gpt, "system_assets_sha256": assets,
            "vendor_manifest_sha256": VENDOR_MANIFEST, "boot_payload": str(boot_path),
            "hardware_boot_test": "pending"}


def verify_image(path, base, system, payload, primary, expected_sha, size):
    digest = hashlib.sha256()
    tail = build.P5_OFF + build.P5_SIZE
    with path.open("rb") as target, base.open("rb") as source:
        actual_gpt = check_gpt(target)
        assert actual_gpt == check_gpt(source)
        target.seek(0)
        if primary:
            source.close()
            source = PRIMARY.open("rb")
        try:
            with (system.open("rb") if system else PRIMARY.open("rb")) as system_file:
                position = 0
                while position < size:
                    # 在各分区边界分块，避免比较时跨入另一个来源。
                    boundary = next((x for x in (build.P4_OFF, build.P5_OFF, tail, size) if x > position))
                    length = min(build.CHUNK, boundary - position)
                    data = target.read(length)
                    assert len(data) == length
                    digest.update(data)
                    if build.P4_OFF <= position < build.P5_OFF:
                        relative = position - build.P4_OFF
                        expected = payload[relative:relative + length]
                    elif build.P5_OFF <= position < tail and not primary:
                        relative = position - build.P5_OFF
                        system_file.seek(min(relative, system.stat().st_size))
                        expected = system_file.read(min(length, max(0, system.stat().st_size - relative)))
                        expected += bytes(length - len(expected))
                    else:
                        source.seek(position)
                        expected = source.read(length)
                    assert data == expected, f"Image mismatch at {position:#x}: {path}"
                    position += length
        finally:
            if primary:
                source.close()
    assert digest.hexdigest() == expected_sha
    return actual_gpt


def assemble(row, system=None):
    model, size = row["model"], row["size"]
    primary = model == "rg34xxsp-2GB"
    base = Path(row["base"])
    source = PRIMARY if primary else base
    output = ROOT / "output" / f"GammaOS-H700-{model}-repaired-{RELEASE}_exp.img"
    partial = output.with_suffix(".img.partial")
    if output.exists() or partial.exists():
        raise FileExistsError(f"保留已有文件，拒绝覆盖：{output}")
    payload = Path(row["boot_payload"]).read_bytes()
    digest = hashlib.sha256()
    print(f"BUILD {model}: {output.name}", flush=True)
    with source.open("rb") as src, partial.open("xb") as dst:
        sparse_file(dst)
        copy_part(src, dst, 0, build.P4_OFF, digest)
        write_block(dst, payload, digest)
        if primary:
            copy_part(src, dst, build.P5_OFF, size - build.P5_OFF, digest)
        else:
            with system.open("rb") as sys_file:
                sys_size = system.stat().st_size
                assert sys_size <= build.P5_SIZE
                copy_part(sys_file, dst, 0, sys_size, digest)
            remaining = build.P5_SIZE - sys_size
            while remaining:
                block = ZERO[:min(remaining, build.CHUNK)]
                write_block(dst, block, digest)
                remaining -= len(block)
            tail = build.P5_OFF + build.P5_SIZE
            copy_part(src, dst, tail, size - tail, digest)
        dst.truncate(size)
        dst.flush()
        os.fsync(dst.fileno())
    print(f"VERIFY {model}: complete readback and partition comparison", flush=True)
    verify_image(partial, base, system, payload, primary, digest.hexdigest(), size)
    partial.rename(output)
    result = dict(row, output=str(output), sha256=digest.hexdigest(),
                  status="built_and_full_readback_verified", sparse_ntfs=True,
                  system_source=str(PRIMARY if primary else system),
                  unchanged=["boot0", "toc1", "gpt", "kernel", "dtb", "vendor", "userdata"])
    if primary:
        result["unchanged"].append("system")
    save_json(output.with_suffix(".img.manifest.json"), result)
    output.with_suffix(".img.sha256").write_text(f"{result['sha256']}  {output.name}\n", encoding="utf-8", newline="\n")
    print(f"DONE {model}: {result['sha256']}", flush=True)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preflight-only", action="store_true")
    args = parser.parse_args()
    WORK.mkdir(parents=True, exist_ok=True)
    sources = [("rg34xxsp-2GB", build.FREEOS_OUT / "FreeOS-H700-rg34xxsp-2GB-fixed-20261115.img")]
    sources += [(model, build.FREEOS_OUT / f"FreeOS-H700-{model}.img") for model in build.H700_MODELS]
    assert len({model for model, _ in sources}) == 7
    assert PRIMARY.stat().st_size == sources[0][1].stat().st_size
    rows = []
    for model, base in sources:
        row = inspect_model(model, base)
        rows.append(row)
        print(f"PREFLIGHT {model}: kernel/DTB preserved; boot and shell verified", flush=True)
    assert rows[0]["boot_sha256"] == PRIMARY_BOOT
    with PRIMARY.open("rb") as handle:
        handle.seek(build.P4_OFF)
        old_primary = components(handle.read(build.P4_SIZE))[1]
    assert sha(old_primary[0]) == rows[0]["kernel_sha256"]
    assert sha(old_primary[3]) == rows[0]["dtb_sha256"]
    assert len({r["system_assets_sha256"]["/system/usr/keylayout/ANBERNIC-keys.kl"] for r in rows}) == 1
    save_json(WORK / "preflight.json", rows)
    if args.preflight_only:
        return
    # 每个机型独立适配 system，防止误用其他机型的输入 profile 或启动配置。
    report = {"release": RELEASE, "status": "building", "images": [],
              "started": datetime.datetime.now().isoformat(), "hardware_boot_test": "pending",
              "source_revision": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()}
    save_json(REPORT, report)
    for row in rows:
        system = None if row["model"] == "rg34xxsp-2GB" else build.prepare_gammaos_system(Path(row["base"]), build.GAMMAOS_TSP_IMG)
        if system:
            with system.open("rb") as handle:
                rd = reader_class()(handle, 0)
                for name, digest in row["system_assets_sha256"].items():
                    if name.endswith(".kl"):
                        continue
                    assert sha(rd.read_file(rd.lookup(name))) == digest, (row["model"], name)
                props = rd.read_file(rd.lookup("/system/build.prop"))
                assert b"GammaOS_Core_Beta3" in props
        report["images"].append(assemble(row, system))
        save_json(REPORT, report)
    report["status"] = "all_images_built_and_full_readback_verified"
    report["finished"] = datetime.datetime.now().isoformat()
    save_json(REPORT, report)
    print(f"ALL DONE: {REPORT}", flush=True)


if __name__ == "__main__":
    main()
