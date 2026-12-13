# GammaOS H700 系统架构说明

## 1. 底层组合模式
Anbernic H700 系列采用 **Linux 4.9.170 内核 + VNDK 29 Vendor (`p6`) + Android 13 GSI System (`p5`)** 的混合架构：
- **Boot (`p4`, 64 MiB)**：Android Boot v2 格式（含 Kernel、GZIP Ramdisk、FDT DTB）。
  - Ramdisk `/init` 负责早期硬件/设备树识别（`androidboot.roc_model`）、`/dev/selinux` 初始化、Magisk `preinit` 与 `post-fs-data` 挂载、`userdata` 自动扩容（`h700-grow-gpt`）。
- **System (`p5`, EXT4)**：LineageOS 20 / Android 13 GSI，包含系统级 init 脚本（`gammaos-h700-handoff.rc`）、按键字符表（`.kcm`）与输入法。
- **Vendor (`p6`, EXT4)**：H700 Mali-G31 MP2 HAL、Realtek 蓝牙 HAL、功耗调控脚本（`h700-power-governor.sh`）、手柄按键布局（`Vendor_0001_Product_0001_Version_0100.kl`）。
- **Userdata (`p7`, EXT4)**：明文交接（`ro.crypto.state=unencrypted` + `trigger nonencrypted`），首次开机自动扩容并按可用空间创建 `/data/swapfile`（zram + swapfile）。

## 2. 关键系统修复模块（`scripts/`）
| 模块 | 作用 |
| :--- | :--- |
| `fix_h700_android13_boot.py` | 补齐 shell ramdisk 跳过 first-stage 后缺失的 `/dev/selinux` 初始化 |
| `fix_h700_zygote_handoff.py` | 修复 `ro.crypto.state` / `nonencrypted` 交接与 `init.h700.rc` 冲突 |
| `fix_h700_gralloc.py` | 注入 H700 图形分配器与显示属性 |
| `fix_h700_controls_display.py` / `fix_h700_native_input.py` | 修复手柄输入、按键回退与显示参数 |
| `h700_power_opt.py` | 亮屏切换性能模式、灭屏切回 `powersave`（基于 `/sys/class/disp/disp/attr/sys` 背光状态） |
| `h700_magisk.py` | 注入 Magisk v31.1 环境、`PATH` bind-mount 与 `magiskpolicy --compile-split` |
| `h700_bluetooth*.py` | 启用 Realtek H5 蓝牙 HAL 与 VINTF manifest |
| `h700_grow_userdata.py` / `h700_image_shrink.py` | 首启 GPT/EXT4 自动扩容与打包前 userdata 缩容 |
