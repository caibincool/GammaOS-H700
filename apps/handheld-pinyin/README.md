# H700 掌机拼音输入法

适用于搭载 Android 13 的 RG34XXSP。按方向键就能拼写中文、选词，也可以输入英文、数字和符号。词库在设备本地查询。输入法包名为 `com.h700.input.pinyin`。

## 在游戏中输入中文

1. 在游戏的姓名输入框打开系统键盘。用方向键移动，按 A 或方向键中心键选择字母。输入 `nihao` 后，移到候选栏选「你好」，或按 X 直接选择当前页第一项。
2. 按 B 收起键盘。如果仍有未选中的拼音，第一次 B 会清除拼音，再按一次即可收起。
3. Eden 的姓名窗口有单独的「OK」。收起键盘后，用方向键选中它，再按中心键确认。若游戏处于暂停状态，按画面上的继续按钮。

RG34XXSP 实测中，方向键和 A 完成了 `nihao` 的拼写和「你好」选词，B 收起键盘，方向键和 A 提交。返回《星露谷物语》角色页后，再打开「名字」字段可读回完整的「你好」。

| 按键 | 功能 |
| --- | --- |
| 方向键、A / 中心键 | 移动焦点、选择 |
| X、Y | 选择本页首项、删除 |
| L1、R1 | 上一页、下一页候选词 |
| B | 清除未确认拼音或收起键盘 |
| 键盘底行 | 切换中英文、大小写、数字和符号，也可打开系统输入法选择器 |

## 安装

正式 APK 位于 `apk/H700-Pinyin-Android13.apk`。可在 Android 输入法设置中启用「掌机离线拼音」并选为当前输入法。也可通过已连接的 ADB 执行以下命令。

```powershell
adb install -r apk/H700-Pinyin-Android13.apk
adb shell ime enable com.h700.input.pinyin/.PinyinService
adb shell ime set com.h700.input.pinyin/.PinyinService
```

## 构建与词库

使用 JDK、Android SDK API 33 的 android.jar、Build Tools 35.0.0，以及本机 H700 发行工具提供的正式签名。在可导入发行工具依赖的 Python 环境中执行以下命令，构建产物位于 `build/H700-Pinyin-Android13.apk`。

```powershell
python build.py --android-jar <Android-SDK>/platforms/android-33/android.jar --build-tools <Android-SDK>/build-tools/35.0.0 --release-tools ../apk-release
```

词库取自 Rime「袖珍简化字拼音」，基于 Android 拼音输入法词库，采用 Apache License 2.0。固定上游版本、源文件校验值、作者和许可证保存在 `dictionary/`，署名、许可证和版本记录也随 APK 分发。[上游对应版本](https://github.com/rime/rime-pinyin-simp/tree/0c6861ef7420ee780270ca6d993d18d4101049d0)

此版 APK 的 SHA-256 为 `d7581c1a97bb257aa8150caad8f331d7e792e92940f6663b4f987b1fb832d3cd`。H700 正式签名证书的 SHA-256 为 `925dd1bc3b6bf58f0273c30a6988f604111f6815cd4b8a271bb3770311ad3b1f`。
