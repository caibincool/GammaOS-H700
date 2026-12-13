"""按发布镜像内的 ext4 边界修订文件，保留块级撤销日志并读回校验。"""
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path, PurePosixPath
import re
import struct
import subprocess
import tempfile

from build_h700_share_image import DEBUGFS, E2FSCK, to_cyg
from freedeck_image_fs import Partition


@dataclass(frozen=True)
class FileEdit:
    data: bytes | Path | None
    mode: int
    uid: int
    gid: int
    context: str


def _quote(value):
    value = str(value)
    if not value or any(c in value for c in '"\r\n\x00\\'):
        raise ValueError(f"无效的 debugfs 参数 {value!r}")
    return '"' + value + '"'


def _run(args, work, log=None, *, debug=False):
    result = subprocess.run([str(v) for v in args], cwd=work, capture_output=True,
                            env={**os.environ, "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8"})
    if log:
        (work/log).write_bytes(result.stdout + result.stderr)
    errors = [s for s in result.stderr.splitlines() if s and not s.startswith(b"debugfs ")]
    if result.returncode or (debug and errors):
        raise RuntimeError((result.stderr + result.stdout)[-2500:].decode("utf-8", "replace"))
    return result.stdout


def _digest(value):
    if isinstance(value, Path):
        with value.open("rb") as stream:
            return hashlib.file_digest(stream, "sha256").hexdigest()
    return hashlib.sha256(value).hexdigest()


def _attributes(fs, path):
    ino = fs.reader.lookup(path)
    if not ino:
        return None
    raw = fs.reader.read_inode(ino)
    mode, uid = struct.unpack_from("<HH", raw)
    gid, links = struct.unpack_from("<HH", raw, 24)
    return mode, uid | (struct.unpack_from("<H", raw, 120)[0] << 16), gid | (struct.unpack_from("<H", raw, 122)[0] << 16), links


def edit_files(image, offset, length, files, work):
    """files 为绝对分区内路径到 FileEdit 的映射，已有文件保留权限与扩展属性。"""
    image, work = Path(image).resolve(strict=True), Path(work).resolve()
    if not image.is_file() or offset < 0 or length < 4096 or offset+length > image.stat().st_size:
        raise ValueError("镜像分区边界不符")
    work.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="edit-", dir=work))
    device = to_cyg(image) + "?offset=" + str(offset)
    part = dict(offset=offset, size=length)
    expected = {}
    commands = []
    dirs = set()
    wanted_attrs = {}
    previous_ea_blocks = set()

    def add_attrs(path, mode, uid, gid):
        name = _quote(path)
        return [f"sif {name} mode 0{mode:o}", f"sif {name} uid {uid}", f"sif {name} gid {gid}"]

    def add_label(path, context):
        if not re.fullmatch(r"u:object_r:[a-zA-Z0-9_]+:s0(?:[,:a-zA-Z0-9.-]*)?", context):
            raise ValueError("Android SELinux 标签不合法")
        local = work / ("ctx-" + hashlib.sha256(context.encode()).hexdigest()[:16])
        local.write_bytes(context.encode("ascii") + b"\0")
        commands.append(f"ea_set -f {_quote(to_cyg(local))} {_quote(path)} security.selinux")

    with image.open("rb") as handle:
        handle.seek(offset+1024)
        sb=handle.read(1024)
        blocks=struct.unpack_from("<I",sb,4)[0] | (struct.unpack_from("<I",sb,336)[0] << 32)
        if (sb[56:58]!=b"\x53\xef" or not 0 < blocks*(1024 << struct.unpack_from("<I",sb,24)[0]) <= length
                or struct.unpack_from("<I",sb,96)[0] & 4):
            raise ValueError("ext4 几何或日志状态不适合离线写入")
        fs = Partition(handle,part)

        def ensure_dir(p, edit):
            if p == "/" or p in dirs:
                return
            parent, name = p.rsplit("/",1)
            ensure_dir(parent or "/",edit)
            old = _attributes(fs,p)
            if old:
                if old[0] & 0o170000 != 0o040000:
                    raise ValueError("父路径不是实际目录 "+p)
            else:
                commands.extend(["cd "+_quote(parent or "/"),"mkdir "+_quote(name)])
                commands.extend(add_attrs(p,0o40775,edit.uid,edit.gid))
                add_label(p,edit.context)
            dirs.add(p)

        for i,(path, edit) in enumerate(files.items()):
            p = PurePosixPath(path)
            if not p.is_absolute() or str(p)!=path or ".." in p.parts or p == PurePosixPath("/"):
                raise ValueError(f"无效镜像文件路径 {path}")
            _quote(path)
            if edit.data is not None:
                ensure_dir(str(p.parent),edit)
            old = _attributes(fs,path)
            local = edit.data if isinstance(edit.data,Path) else work/f"file-{i}"
            expected[path] = _digest(edit.data) if edit.data is not None else None
            if edit.data is None and old is None:
                continue
            if old and (old[0] & 0o170000 != 0o100000 or old[3]!=1):
                raise ValueError("仅支持无其他硬链接的普通文件 "+path)
            if old and expected[path] is not None and fs.hash(path)==expected[path]:
                continue
            if edit.data is not None and not isinstance(edit.data,Path):
                local.write_bytes(edit.data)
            commands.append("cd "+_quote(p.parent))
            attrs=[]
            if old:
                inode=fs.reader.read_inode(fs.reader.lookup(path))
                previous_ea_blocks.add(struct.unpack_from("<I",inode,104)[0] | (struct.unpack_from("<H",inode,118)[0]<<32))
                listed=_run([DEBUGFS,"-R","ea_list "+_quote(path),device],work,debug=True)
                names=re.findall(rb"(?m)^  ([^\s]+) \(\d+\)(?: =|\r?$)",listed)
                if len(names)!=sum(bool(line.strip()) and line.startswith(b"  ") for line in listed.splitlines()):
                    raise ValueError("无法完整确认原扩展属性 "+path)
                for j,key in enumerate(names):
                    name=key.decode("ascii")
                    attr=work/f"attr-{i}-{j}"
                    _run([DEBUGFS,"-R",f"ea_get -f {_quote(to_cyg(attr))} {_quote(path)} {_quote(name)}",device],work,debug=True)
                    attrs.append((name,attr))
                    # 旧版 debugfs 删除 inode 时可能遗留独立的扩展属性块。
                    commands.append(f"ea_rm {_quote(p.name)} {_quote(name)}")
                commands.append("rm "+_quote(p.name))
            if edit.data is None:
                continue
            commands.append(f"write {_quote(to_cyg(local.resolve()))} {_quote(p.name)}")
            mode,uid,gid=(old[:3] if old else (0o100000 | edit.mode,edit.uid,edit.gid))
            commands.extend(add_attrs(path,mode,uid,gid))
            wanted_attrs[path]=(mode,uid,gid)
            for key,attr in attrs:
                commands.append(f"ea_set -f {_quote(to_cyg(attr))} {_quote(path)} {_quote(key)}")
            if not old or not any(key=="security.selinux" for key,_ in attrs):
                add_label(path,edit.context)
    if not commands:
        return expected
    batch=work/"apply.commands";undo=work/"original.e2undo"
    batch.write_text("\n".join(commands)+"\n",encoding="utf-8",newline="\n")
    try:
        _run([DEBUGFS,"-w","-z",to_cyg(undo),"-f",to_cyg(batch),device],work,"debugfs.log",debug=True)
        with image.open("r+b") as h:
            os.fsync(h.fileno())
        with image.open("rb") as h:
            fs=Partition(h,part)
            for path,digest in expected.items():
                actual=fs.hash(path) if fs.reader.lookup(path) else None
                if actual!=digest or (path in wanted_attrs and _attributes(fs,path)[:3]!=wanted_attrs[path]):
                    raise ValueError("文件或权限回读不匹配 "+path)
        check=subprocess.run([str(E2FSCK),"-f","-n",device],capture_output=True,env={**os.environ,"LC_ALL":"C"})
        report=check.stdout+check.stderr
        (work/"fsck.log").write_bytes(report)
        if check.returncode or b"Fix? no" in report:
            # debugfs 1.44 可能在删除 inode 时遗留原有的外部属性块，仅修复全检确认的计数差异。
            lines=report.decode("utf-8","replace").splitlines()
            bitmap=next((s.split(":",1)[1].split() for s in lines if s.startswith("Block bitmap differences:")),[])
            allowed=[r"Pass [1-5]: .*",r"e2fsck [\d.]+ .*",r".*: [\d,]+/[\d,]+ files .*",r".*WARNING: Filesystem still has errors.*",
                     r"Block bitmap differences: .*",r"Free (?:blocks|inodes) count wrong(?: for group #\d+)? \(\d+, counted=\d+\)\.",r"Fix\? no"]
            if (not all(not line.strip() or any(re.fullmatch(pattern,line) for pattern in allowed) for line in lines)
                    or any(not re.fullmatch(r"-\d+",v) or int(v[1:]) not in previous_ea_blocks for v in bitmap)
                    or not (bitmap or any(s.startswith(("Free blocks count wrong", "Free inodes count wrong")) for s in lines))):
                raise ValueError("ext4 全检发现其他异常，见 "+str(work/"fsck.log"))
            fsundo=work/"fsck.e2undo"
            repair=subprocess.run([str(E2FSCK),"-f","-p","-z",to_cyg(fsundo),device],capture_output=True)
            (work/"fsck-accounting.log").write_bytes(repair.stdout+repair.stderr)
            if repair.returncode not in (0,1):
                raise ValueError("ext4 块统计修复失败")
            out=_run([E2FSCK,"-f","-n",device],work,"fsck-final.log")
            if b"Fix? no" in out or b"WARNING:" in out:
                raise ValueError("ext4 块统计复检失败")
    except BaseException:
        tool=Path(DEBUGFS).with_name("e2undo.exe")
        fsundo=work/"fsck.e2undo"
        if fsundo.exists() and fsundo.stat().st_size:
            _run([tool,"-o",str(offset),to_cyg(fsundo),to_cyg(image)],work,"rollback-accounting.log")
        if undo.is_file() and undo.stat().st_size:
            _run([tool,"-o",str(offset),to_cyg(undo),to_cyg(image)],work,"rollback.log")
        raise
    return expected
