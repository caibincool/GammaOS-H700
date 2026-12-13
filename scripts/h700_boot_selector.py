"""统一 H700 机型选择器的启动参数来源。"""

SELECTOR = "grow/free-selector-init.sh"
MODEL_ARGS = ("androidboot.roc_model=", "androidboot.roc_sticks=")


def uses_uboot_selector(entries):
    return any(name == SELECTOR for name, _, _ in entries)


def model_cmdline(cmdline):
    # U-Boot 已设置机型和摇杆数量，早期 init 会拒绝重复的机型参数。
    return " ".join(arg for arg in cmdline.split() if not arg.startswith(MODEL_ARGS))
