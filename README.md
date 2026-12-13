# Obsidian-Launcher

Windows 上的 Obsidian 外部启动器。冷启动时，动画和 Obsidian 同时运行。动画先按上次保存的窗口位置显示，再对齐实际窗口。工作区就绪且 Obsidian 自己的启动画面消失时，启动器撤掉动画。

## 启动方式

本机已接入开始菜单。照常搜索 **Obsidian** 并按 Enter 即可。找到已有的 Obsidian 窗口时，启动器会尝试直接唤起它。等待期间可以按 `Esc` 跳过动画。当前超时上限为 **20 秒**，超时后 Obsidian 可以继续加载。

在其他 Windows 机器上，使用带 Tkinter 的 Python 运行 `launcher.pyw`。在 `config.json` 中把 `obsidian_exe` 设为本机 `Obsidian.exe` 的绝对路径。就绪检测依赖已启用的 Obsidian CLI，以及与程序同目录的 `Obsidian.com`。就绪信号已在 Obsidian 1.15.1 上验证。GIF 解码使用 Pillow。

## 更换动画

将新素材保存为 `assets/startup.gif`，覆盖同名文件即可。本机完整路径为 `D:\obsidian-launcher\assets\startup.gif`。启动器在下一次冷启动时读取素材。

| 项目 | 要求 |
| --- | --- |
| 文件名和格式 | `startup.gif`，标准 GIF，支持单帧和多帧 |
| 文件大小 | 最多 10 MiB（10,485,760 字节） |
| 画面尺寸 | 长边最多 1920 像素，画布总像素最多 2,073,600 |
| 帧数 | 最多 240 帧 |

素材等比缩放并居中裁切，铺满整个启动窗口。建议使用接近 3:2 的清晰横版素材，将关键内容放在中心。多帧 GIF 按素材帧时长循环，帧间隔最低按 25 毫秒处理。素材缺失、损坏、超限或解码器不可用时显示圆点动画。

## 配置与维护

- `launcher.pyw` 负责启动 Obsidian、对齐启动窗口和判断退出时机。
- `startup_animation.py` 负责校验、解码和全窗播放 GIF。
- `config.json` 中的 `obsidian_exe` 指定启动目标，`timeout_ms` 设定兜底时间。
- `assets/startup.gif` 是日常更换动画的入口。
- 素材构图、裁切和整窗验收详见[GIF 生成协议 V3.0](Obsidian-GIF-Generation-Protocol-V3.0.md)。
- 变更确认、验收和回退流程详见[维护协议](MAINTENANCE.md)。
- 项目目标和边界详见[开发协议 V1.0](Obsidian-Launcher-Protocol-V1.0.md)。
