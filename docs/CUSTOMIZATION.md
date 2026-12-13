# 定制与二次修改指南

本仓库将镜像构建拆分为纯文本配置（`system/`）、独立开源 App（`apps/`）和 Python 模块化补丁（`scripts/`），方便开发者直接修改并重新打包。

## 1. 修改按键布局与菜单行为
- **通用手柄键表**：编辑 [`system/keylayout/h700-ANBERNIC.kl`](../system/keylayout/h700-ANBERNIC.kl)。
- **RG34XXSP 菜单键双触发防抖**：在 `scripts/h700_share_input.py` 或 `scripts/integrate_freedeck_h700.py` 中调整 `BUTTON_MODE`（扫描码 `312`）与 `354 -> BUTTON_16` 的映射逻辑。

## 2. 修改 CPU/GPU 亮灭屏功耗策略
- 逻辑位于 [`scripts/h700_power_opt.py`](../scripts/h700_power_opt.py) 中的 `POWER_GOVERNOR_SH`。
- H700 必须通过 `/sys/class/disp/disp/attr/sys` 中的 `backlight(  0)` 判断灭屏，不能依赖 `/sys/class/graphics/fb0/blank`。
- 修改后重新打包镜像即可生效，或编译 [`apps/wake-patch/build_wake_patch_apk.py`](../apps/wake-patch/build_wake_patch_apk.py) 在实机上开关该服务。

## 3. 修改首启初始化与 Swap 策略
- 首启脚本模板位于 [`system/init/h700-initial-setup.sh`](../system/init/h700-initial-setup.sh) 与 [`system/init/h700-enable-swap.sh`](../system/init/h700-enable-swap.sh)。
- 如需调整 1GB/2GB 机型的 `swapfile` 容量档位，直接修改 `h700-enable-swap.sh` 后运行 `h700_grow_userdata.optimize_setup_swap` 或整包构建即可。

## 4. 修改或编译开源 App
- **掌机拼音输入法 (`apps/handheld-pinyin/`)**：完整 Java 源码 + Rime 词库，运行 `python -X utf8 apps/handheld-pinyin/build.py` 编译。
- **桌面切换器 (`apps/home-switcher/`)**：修改 `build_home_apk.py` 中的候选包名/菜单项后，运行 `python -X utf8 apps/home-switcher/build_home_apk.py` 输出 `output/apps/Home.apk`。

## 5. 添加新 H700 衍生机型
1. 在 `scripts/h700_common.py` 中将新机型代号加入 `NO_STICK_MODELS` 或 `WITH_STICK_MODELS`。
2. 在 `scripts/h700_boot_selector.py` 和 `scripts/h700_share_input.py` 中补充该机型的内核参数与摇杆/按键预设。
