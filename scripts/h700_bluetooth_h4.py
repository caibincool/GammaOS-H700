"""限定蓝牙 HAL 版本，修正 H4 无效包头导致的退出。"""
import hashlib
import struct


LIBRARY = '/lib64/hw/android.hardware.bluetooth@1.0-impl.so'
ORIGINAL_SHA = 'be01fda71d05b6ad2bb50b003b8877bd413b50284df7ccfcc1b74235b9e23039'
PATCH_OFFSET = 0xA6DC
ORIGINAL = bytes.fromhex('1f2003d50154fb50')
# 清除无效包类型，再跳至原函数的返回路径。
PATCH = struct.pack('<II', 0xB9000000 | (52 << 10) | (20 << 5) | 31,
                    0x14000000 | (((0xE644 - 0xE6E0) // 4) & 0x3FFFFFF))


def fix_library(data):
    restored = data[:PATCH_OFFSET] + ORIGINAL + data[PATCH_OFFSET + len(PATCH):]
    if hashlib.sha256(restored).hexdigest() != ORIGINAL_SHA or data[PATCH_OFFSET:PATCH_OFFSET + len(PATCH)] not in (ORIGINAL, PATCH):
        raise ValueError('蓝牙 HAL 版本与已审查的构建不同')
    return data[:PATCH_OFFSET] + PATCH + data[PATCH_OFFSET + len(PATCH):]
