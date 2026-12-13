# `resources/` 目录说明

本目录在开源仓库中默认保持为空（除本说明文件外），所有镜像、第三方 APK 与预编译二进制均需由构建者自行准备。

## 推荐目录结构

```text
resources/
├── images/
│   ├── esde/GammaOS-H700-<model>.img         # 用于 ES-DE 整合的 H700 基础镜像
│   ├── freedeck/GammaOS-H700-<model>.img     # 用于 FreeDeck 整合的 H700 基础镜像
│   └── freeos/FreeOS-H700-<model>.img        # （可选）从零拼装实验镜像时使用的 FreeOS 底座
├── magisk/
│   └── Magisk-v31.1.apk                      # （可选）从官方 Magisk 发布页获取
├── grow/
│   └── h700-grow-gpt                         # （可选）arm64 静态编译的 GPT 扩容工具
├── bluetooth/                                # （可选）VNDK-29 Realtek H5 蓝牙 HAL 二进制
│   ├── libbt-vendor.so
│   ├── h700-bt-wake
│   ├── android.hardware.bluetooth@1.0-impl.so
│   └── android.hardware.bluetooth@1.0-service
├── frontends/                                # （可选）ES-DE.apk / FreeDeck.apk
└── emulators/                                # （可选）RetroArch.apk / PPSSPP.apk / ARMSX2.apk
```

完整清单见 [`config/resources.manifest.json`](../config/resources.manifest.json)。
