# GammaOS H700 Open-Source Build & System Integration

Anbernic **Allwinner H700** 全系列（Android 13 GSI / GammaOS Core + Linux 4.9.170 / VNDK 29）可开源系统源码、构建框架与硬件适配脚本仓库。

> [!IMPORTANT]
> 本仓库 **不包含任何预装资源**（无游戏 ROM、无 BIOS、无 Switch `prod.keys`/固件、无封面媒体库、无第三方商业或独立模拟器 APK、无预编译系统镜像）。所有外部底包、工具链与可选预装软件均通过 `resources/` 与环境变量由构建者自行提供。

---

## 支持机型矩阵（12 款 H700 掌机）

| 分级 (`--tier`) | 机型标识 (`--images`) | 硬件说明 |
| :--- | :--- | :--- |
| `no-stick`（无摇杆） | `rg28xx`, `rgsp`, `rg35xxsp`, `rg35xxplus`, `rg34xx` | 1GB RAM（典型），默认排除高阶平台配置 |
| `with-stick`（带摇杆） | `rg35xxh`, `rg34xxsp`, `rg34xxsp-2GB`, `rg40xxh`, `rg40xxv`, `rg35xxpro`, `rgcubexx` | 含双摇杆/单摇杆映射与高阶前端/模拟器钩子 |

---

## 仓库结构

```text
GammaOS-H700-OpenSource/
├── README.md
├── config/
│   ├── paths.example.env          # 外部工具链与底包路径环境变量模板
│   └── resources.manifest.json    # 用户自备底包、HAL 与可选组件清单
├── docs/
│   ├── ARCHITECTURE.md            # H700 分区布局、Android 13 + VNDK29 引导与交接架构
│   └── CUSTOMIZATION.md           # 电源策略、按键映射、蓝牙、Magisk 与前端定制指南
├── apps/
│   ├── handheld-pinyin/           # 掌机拼音输入法完整 Java/Rime 源码与 build.py
│   ├── home-switcher/             # Home.apk (桌面切换转发器) 源码/Smali 与构建脚本
│   └── wake-patch/                # H700-Wake-Patch.apk 唤醒补丁构建脚本
├── system/
│   ├── init/                      # h700-initial-setup.{rc,sh}, swap, boot-io, BT init.rc
│   ├── keylayout/                 # H700 安伯尼克手柄按键布局 (.kl)
│   ├── vintf/                     # VINTF manifest 与硬件权限 XML
│   └── frontend-hooks/            # ES-DE / FreeDeck 首启钩子与模拟器纯文本配置模板
├── scripts/
│   ├── build_h700_image.py        # 统一构建入口 (--edition freedeck|esde, --tier ...)
│   ├── h700_common.py             # 机型列表与镜像解析
│   ├── h700_paths.py              # 环境变量与目录解析（无硬编码私人路径）
│   ├── lib/                       # 自包含 ext4 只读解析与 boot_v2/cpio/eGON 工具
│   ├── ...                        # 各模块修复、电源、蓝牙、Magisk、扩缩容脚本
│   └── tests/                     # 语法、导入与 CLI 冒烟测试
└── resources/                     # 留空占位：放置用户自备的底包 .img 与可选二进制
```

---

## 快速开始

### 1. 准备依赖工具
- **Python 3.11+**
- **e2fsprogs**（`debugfs`, `e2fsck`, `resize2fs`）：Linux/macOS 可直接通过包管理器安装；Windows 可使用 Cygwin/MSYS2 编译版并通过 `E2FSPROGS_BIN` 指定目录。
- **可选（仅重新编译 APK 时需要）**：Java JDK + `apktool` + `zipalign` + `apksigner`（通过 `APKTOOL` / `ZIPALIGN` / `APKSIGNER` 或 `PATH` 指定）。

参考 [`config/paths.example.env`](config/paths.example.env) 配置环境变量，或直接将底包放入 `resources/`（详见 [`resources/README.md`](resources/README.md)）。

### 2. 编译开源自研 APK（可选）
```powershell
# 编译掌机拼音输入法
python -X utf8 apps/handheld-pinyin/build.py

# 编译 Home 桌面切换转发器 (输出至 output/apps/Home.apk)
python -X utf8 apps/home-switcher/build_home_apk.py

# 编译 H700 唤醒/电源优化切换补丁 (输出至 output/apps/H700-Wake-Patch.apk)
python -X utf8 apps/wake-patch/build_wake_patch_apk.py
```

### 3. 构建 / 修改 H700 镜像
将你自己的基础镜像（如 `GammaOS-H700-rg34xxsp-2GB.img`）放到 `resources/images/esde/` 或通过 `--image-dir` 指定：

```powershell
# 查看统一入口参数
python -X utf8 scripts/build_h700_image.py --help

# 示例：基于自备底包构建无摇杆 FreeDeck 钩子版
python -X utf8 scripts/build_h700_image.py --edition freedeck --tier no-stick --images rg28xx --image-dir ./resources/images/freedeck

# 示例：基于自备底包构建带摇杆 ES-DE 钩子版
python -X utf8 scripts/build_h700_image.py --edition esde --tier with-stick --images rg34xxsp-2GB --image-dir ./resources/images/esde --replace-existing
```

---

## 修改与二次开发
详见：
- [架构说明 (docs/ARCHITECTURE.md)](docs/ARCHITECTURE.md)
- [定制与修改指南 (docs/CUSTOMIZATION.md)](docs/CUSTOMIZATION.md)
