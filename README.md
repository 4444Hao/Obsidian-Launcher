# Obsidian-Launcher

**给 Obsidian 的启动等待换一段自己的动画。**

笔记越积越多、启用的插件越来越多，Obsidian 冷启动有时要等上 5 秒甚至更久。这个 Windows 外部启动器在 Obsidian 初始化的同时播放 GIF，画面随窗口对齐并铺满。工作区就绪、Obsidian 自带的加载画面消失后，动画随即撤下。

换动画只需替换 `assets/startup.gif`。也可以把 [GIF 生成协议 V3.0](Obsidian-GIF-Generation-Protocol-V3.0.md) 发给 ChatGPT，按自己的主题制作素材。

## 使用方式
对 Agent 的提示词：
```text
请帮我在这台 Windows 电脑上配置 Obsidian-Launcher。先阅读项目的 README.md 和 MAINTENANCE.md，只读检查 Python、Tkinter、Pillow、Obsidian.exe 和同目录的 Obsidian.com，并确认 Obsidian CLI 是否已启用。

告诉我需要改动什么，等我确认后再把 config.json 中的 obsidian_exe 设为实际安装路径。如果需要安装依赖、启用 CLI 或接入开始菜单，请一并列入方案。测试时用 launcher.pyw 冷启动，确认 GIF 铺满窗口、工作区就绪后撤掉动画，以及 Esc 跳过后 Obsidian 继续运行。最后告诉我日常从哪里启动、如何替换 assets/startup.gif，以及哪些行为已经验证。
```

## 自定义 GIF

把素材保存为 `assets/startup.gif` 并覆盖同名文件，下次冷启动就会播放。要交给 ChatGPT 制作，可以附上协议并描述想要的效果，例如「按 V3.0 生成琥珀色终端里的关系图谱生长动画，交付可替换的 `startup.gif`。」

| 项目 | 要求 |
| --- | --- |
| 文件名和格式 | `startup.gif`，标准 GIF，支持单帧和多帧 |
| 文件大小 | 最多 10 MiB（10,485,760 字节） |
| 画面尺寸 | 长边最多 1920 像素，画布总像素最多 2,073,600 |
| 帧数 | 最多 240 帧 |

画面等比缩放并居中裁切。建议用接近 **3:2** 的清晰横版素材，把重要文字和图形放在中心。多帧 GIF 按素材的帧时长循环，帧间隔最低按 25 毫秒处理。素材缺失、损坏、超限或解码器不可用时，启动器会显示圆点动画。

参考样式：

<img src="./assets/01startup.gif" width="500" alt="Startup Animation">
<img src="./assets/06startup.gif" width="500" alt="Startup Animation">
<img src="./assets/startup.gif" width="500" alt="Startup Animation">

## 配置与维护

- `launcher.pyw` 负责启动 Obsidian、对齐窗口和判断退出时机。
- `startup_animation.py` 负责素材校验、解码和全窗播放。
- `config.json` 中的 `obsidian_exe` 指定启动目标，`timeout_ms` 设定兜底时间。
- 备份、验收和回退流程见[维护协议](MAINTENANCE.md)。
