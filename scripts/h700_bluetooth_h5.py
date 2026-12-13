"""修正已知 H700 蓝牙桥的 H5 帧结束判断与 H4 长度。"""
import hashlib
import struct


ORIGINAL_SHA = '8aae3896edb528403673fdd2a9a11e8d99af762ec764300bf57c9c02b8d80d07'


def instructions(*values):
    return struct.pack('<' + 'I' * len(values), *values)


# 解码器以 0 表示未结束，以载荷长度加一表示完整帧。只给完整帧发送 ACK。
PATCHES = (
    (0x1C74, bytes.fromhex('e873e039f6776039f503002a'),
     instructions(0x34FFFEC0, 0x39E073E8, 0x51000415)),
    # 处理 ACL、SCO、Event。向 H4 传递实际载荷长度。
    (0x1CAC, bytes.fromhex('c80e0012c90a1f121f1100712419427a81fcff54'),
     instructions(0x396077F6, 0x12000EC8, 0x51000909, 0x7100093F, 0x54FFFC88)),
)


def fix_vendor_bridge(data):
    original = bytearray(data)
    patched = bytearray(data)
    for offset, before, after in PATCHES:
        end = offset + len(before)
        if data[offset:end] not in (before, after):
            raise ValueError('H700 蓝牙桥指令与已审查版本不符')
        original[offset:end] = before
        patched[offset:end] = after
    if hashlib.sha256(original).hexdigest() != ORIGINAL_SHA:
        raise ValueError('H700 蓝牙桥的版本与已审查版本不符')
    return bytes(patched)
