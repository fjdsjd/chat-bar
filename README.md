<p align="center">
  <img src="docs/media/header.svg" alt="Chat Bar · 酒鬼女神的酒诡 AI 对战 MOD" width="100%">
</p>

<h2 align="center">她说这杯是水，你敢喝吗？</h2>

<p align="center">
  和梵醺儿共选三杯酒，趁她犹豫时开麦套话。<br>
  <b>本地 AI 对战</b> · <b>实时对话</b> · <b>日语配音 × 中文字幕</b>
</p>

<p align="center">
  <a href="https://github.com/fjdsjd/chat-bar/releases/tag/models-v1.0.2"><b>模型下载</b></a> ・
  <a href="docs/models.md">模型恢复</a> ・
  <a href="安装说明.txt">安装说明</a> ・
  <a href="brain/README.md">智能体设计</a>
</p>

<p align="center">
  <img src="docs/media/duel.gif" width="864" alt="梵醺儿思考、出牌，吧台上的牌背随之减少，随后选杯举杯">
  <br><sub>梵醺儿出牌、选杯、举杯　·　三段实机录屏均已剪辑加速</sub>
</p>

| 偷偷查一杯 | 试探她的口风 |
| :---: | :---: |
| ![用手牌查验后，只有被查的那一杯显示度数](docs/media/cards.gif) | ![玩家在独立输入框中打字，梵醺儿根据问题接话](docs/media/chat.gif) |
| 确认前，酒组度数公开。打乱后各自查验，结果只有自己能看见。 | 按 <kbd>C</kbd> 打字或按住 <kbd>V</kbd> 说话。她会看局面接话，也可能故意误导你。 |

## 第一局怎么玩

梵醺儿会根据自己知道的酒度数、手牌和你的剩余牌数决定出牌或选杯。你能从她面前的牌背数出余牌，猜她还留了什么。卡牌随玩家升级，开场、教学、关键剧情和结局保留原版演出。

| 想做什么 | 操作 |
| --- | --- |
| 打字试探她 | <kbd>C</kbd> 打开输入框，<kbd>Enter</kbd> 发送，<kbd>Esc</kbd> 关闭。拼音选词后再按一次回车发送 |
| 开麦插话 | 按住 <kbd>V</kbd> 说话，松开发送。也可以改成按一下开始、再按一下发送 |
| 调整 AI | 按 <kbd>F8</kbd> 或进入 **设置 → AI 配置**。可换配音和字幕，也可以关闭 AI 对战，保留聊天并按原版规则对局 |
| 听她在一侧耳边说话 | 戴上立体声耳机。耳语只影响这句对白，音量跟随 **设置 → 声音 → 语音音量** |

## 下载与启动

> [!IMPORTANT]
> 本仓库提供非官方模组源码和[微调模型](https://github.com/fjdsjd/chat-bar/releases/tag/models-v1.0.2)。GitHub 的 **Source code** 压缩包和模型文件都不能单独启动游戏。原版游戏、剧本、参考配音、便携运行环境及玩家数据未随仓库发布。

**已有完整便携版**　适用 Windows 10/11 x64，Steam 版《酒鬼女神的酒诡》Ver.1.0.2，Build 27430232。

1. 在 Steam 启动一次原版并退出。把便携包完整解压到独立、可写的目录，保留 `.runtime`。
2. 双击 **硬件检测.cmd**，再运行 **开始游戏.cmd**。本地模式无需密钥。等到「语音已就绪」后进入剧情，对战默认开启。
3. 想用远程模型，在 **AI 配置** 选服务、填写自己的 API Key 并测试连接。对话和相关场景信息会发往所选服务，可能产生费用。

模组运行时会临时使用原版存档位置。等游戏和启动器完全退出，再从 Steam 启动原版。异常退出后请先按[存档恢复说明](安装说明.txt)处理。

<details>
<summary><b>我的电脑能开哪些功能？</b></summary>

| 功能 | 最低配置 |
| --- | --- |
| 远程文字与对战 | 可运行原版的 Windows 10/11 x64，能连接所选服务 |
| 麦克风输入 | 4 个物理核心、8 GB 内存、可用麦克风 |
| 远程对话 + 本地配音 | 4 个物理核心、16 GB 内存、6 GB NVIDIA 独显 |
| 本地 Qwen3 4B 对战 + 配音 | 4 个物理核心、16 GB 内存、8 GB NVIDIA 独显，支持 Vulkan |

两档本地显卡推理都要求 NVIDIA 580 系列或更新驱动、CUDA 计算能力至少 7.5。启动器还会检查可用显存。可选项以实际检测结果为准，详见[最低运行标准](安装说明.txt)。

</details>

## 梵醺儿的声音

两款 GPT-SoVITS 模型使用同一批 **709 段** 配音微调。默认日语配音、简体中文字幕，也可分别切换中日文。切换模型后先加载和预热，再边合成边播放。

| 模型 | 输出采样率 | 下载声学权重 |
| --- | ---: | --- |
| **V2 Pro** · 默认 | 32 kHz | [fanxuner-v2pro.pth · 162 MB](https://github.com/fjdsjd/chat-bar/releases/download/models-v1.0.2/fanxuner-v2pro.pth) |
| **V5 Turbo** | 48 kHz | [fanxuner-v5turbo.pth · 766 MB](https://github.com/fjdsjd/chat-bar/releases/download/models-v1.0.2/fanxuner-v5turbo.pth) |

两款共用 [语义模型 · 155 MB](https://github.com/fjdsjd/chat-bar/releases/download/models-v1.0.2/fanxuner.ckpt)、[韵律数据和校验清单](https://github.com/fjdsjd/chat-bar/releases/tag/models-v1.0.2)。

**从源码恢复模型**　使用 Python 3.12，在项目根目录运行。第一条下载两款语音所需的项目权重，第二条离线核验。已有完整便携包的玩家可以跳过。

```powershell
python -B tools/restore_models.py
python -B tools/restore_models.py --check
```

另有[独立 LoRA、上游模型和手动放置说明](docs/models.md)。下载支持断点续传和 SHA-256 校验。脚本会保留已有的不同版本文件。

## 参与开发

| 入口 | 内容 |
| --- | --- |
| [app](app) | Windows 启动、存档隔离、硬件检测、原版界面和音频服务 |
| [brain](brain) | LangGraph 决策、人物设定、牌效和工具调用 |
| [story](story) | 剧情索引、Lua 事件、出牌和选杯规则 |
| [voice](voice) | 语音预处理、微调和流式推理。旧实验代码不代表当前可选模型 |
| [tools](tools) · [tests](tests) | 模型恢复、打包、Python 和 Lua 测试 |

<details>
<summary><b>测试命令与本地开发依赖</b></summary>

在源码目录使用 Python 3.12 即可运行以下离线测试。

```powershell
python -B -m unittest discover -s tests -p "test_hardware.py"
python -B -m unittest discover -s tests -p "test_restore_models.py"
```

- 完整运行需匹配的游戏、UE4SS、Python 环境、模型服务和本地语音资源。推荐在干净便携版的独立副本中合并源码，保留运行环境和剧情索引。
- `story/build.py` 从本地 `story/.extract/` 构建剧情索引。C# 辅助工具可通过 MSBuild 的 `ParserPath` 指定解析库目录，默认使用 `.runtime/parser`。
- 离线语音工具通过 `CHAT_BAR_VOICE_LAB`、`CHAT_BAR_STEAMAPPS` 和 `CHAT_BAR_MODEL_SEED` 指定本机素材、Steam 库和可选模型缓存。
- 准备好依赖后运行 `python -B -m tools.package_portable` 检查打包清单。请勿上传密钥、存档、日志、游戏原始素材或运行过的工作目录。

</details>

---

<p align="center"><sub>Chat Bar 是非官方玩家模组。原游戏及第三方组件的权利归各自权利人所有。</sub></p>
