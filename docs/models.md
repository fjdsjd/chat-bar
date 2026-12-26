[← 返回首页](../README.md)

# 恢复模型文件

这份指南适合补回缺失权重，或在另一套开发环境中复现模型配置。完整便携版已经包含推理需要的文件。

## 一次恢复

在项目根目录用 Python 3.12 运行，无需安装第三方 Python 包。只恢复本项目的语音推理文件约需 **1.08 GB**。

```powershell
python -B tools/restore_models.py
```

想把独立 LoRA 和上游模型也一起保存，使用下面两条命令。共 14 个文件，约 **4.54 GB**。第二条在断网时也能运行。

```powershell
python -B tools/restore_models.py --lora --include-upstream
python -B tools/restore_models.py --lora --include-upstream --check
```

| 参数 | 用途 |
| --- | --- |
| `--root "D:\ChatBar"` | 指定项目目录，文件会放到其下的 `.runtime` 中。不要把路径指向游戏本体 |
| `--check` | 仅读取已选文件，核对长度和 SHA-256，不下载或写入 |
| `--lora` | 附加 V5 Turbo 的独立 LoRA。使用已合并的推理权重时无需再次加载 |
| `--include-upstream` | 另从 Hugging Face 下载固定版本的本地对话、语音识别和合成依赖 |

中断后重跑相同命令即可续传。如果已有文件内容不同，工具会报错并保留原件。先检查并备份有冲突的文件，再决定是否移走。完整的开发版 `report.json` 可以保留额外的训练字段，工具会逐项核对发布版所需字段。

## 手动下载

打开 [GitHub Release](https://github.com/fjdsjd/chat-bar/releases/tag/models-v1.0.2)，下载所需文件。除 `contour.npz` 外，下面的文件都放到 `.runtime/voice/gsv/`。

| 文件 | 用途 |
| --- | --- |
| [fanxuner.ckpt](https://github.com/fjdsjd/chat-bar/releases/download/models-v1.0.2/fanxuner.ckpt) | 两款配音共用的语义模型 |
| [fanxuner-v2pro.pth](https://github.com/fjdsjd/chat-bar/releases/download/models-v1.0.2/fanxuner-v2pro.pth) | 默认 V2 Pro 声学模型 |
| [fanxuner-v5turbo.pth](https://github.com/fjdsjd/chat-bar/releases/download/models-v1.0.2/fanxuner-v5turbo.pth) | V5 Turbo 声学模型 |
| [contour.npz](https://github.com/fjdsjd/chat-bar/releases/download/models-v1.0.2/contour.npz) | 韵律数据。放到 `.runtime/voice/contour.npz` |
| [report.json](https://github.com/fjdsjd/chat-bar/releases/download/models-v1.0.2/report.json) | 权重和语料索引的校验信息 |
| [v5turbo-lora.safetensors](https://github.com/fjdsjd/chat-bar/releases/download/models-v1.0.2/v5turbo-lora.safetensors) | 可选的独立适配器 |

可在下载目录运行 `Get-FileHash .\fanxuner-v2pro.pth -Algorithm SHA256`，与 [SHA256SUMS.txt](https://github.com/fjdsjd/chat-bar/releases/download/models-v1.0.2/SHA256SUMS.txt) 中对应的值比较。全部文件的目标路径、下载地址、精确字节数和哈希见 [models.json](../tools/models.json)。

## 上游与运行环境

- [Qwen3 4B Instruct 2507 · Q4_K_M](https://huggingface.co/unsloth/Qwen3-4B-Instruct-2507-GGUF) 负责本地对话和决策。
- [SenseVoice INT8](https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17) 负责麦克风输入的本地识别。
- [GPT-SoVITS](https://github.com/RVC-Boss/GPT-SoVITS) 的中文 RoBERTa 和 V5 声码器取自[上游模型库](https://huggingface.co/lj1995/GPT-SoVITS)。请遵守对应项目和模型的使用条款。

**核验通过只代表所选模型文件齐全。** 运行模组还需原版游戏、匹配的剧情索引、UE4SS、Python 与推理服务、语音参考资料等。训练使用 709 段配音，便携版推理保留其中符合时长等条件的 375 段参考音频及对应特征。原始音频和游戏剧本未随 Release 分发。具体依赖可查阅[语音清单](../tools/portable_voice.py)和[打包代码](../tools/package_portable.py)。
