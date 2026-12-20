# ASR 本地部署说明

最后更新：2026-12-04

## 1. 已安装

| 组件 | 版本 |
| --- | --- |
| faster-whisper | 1.2.1 |
| ctranslate2 | 4.9.1 |
| Python | 3.13（Anaconda） |
| ffmpeg | 4.2.11 |

## 2. 模型

- 主模型：`Systran/faster-whisper-medium`
  - 本地路径：`D:\buaa_asr_models\faster-whisper-medium`
  - 大小：约 1.53 GB
- 备用：`Systran/faster-whisper-small`
  - 本地路径：`D:\buaa_asr_models\faster-whisper-small`
  - 大小：约 483 MB
- 设备：`auto`（优先 CUDA float16，失败自动回退 CPU int8）

## 3. 配置

`<data>/asr.config.json`（本机为 `data/asr.config.json`，已被 gitignore）：

```json
{
  "backend": "faster-whisper",
  "model": "medium",
  "model_path": "D:\\buaa_asr_models\\faster-whisper-medium",
  "device": "auto",
  "beam_size": 1,
  "condition_on_previous_text": false,
  "hallucination_silence_threshold": 2.0,
  "prompt": "以下是课堂普通话讲解，请使用简体中文。"
}
```

GPU 依赖：复用 `torch/lib` 里的 `cublas64_12.dll` / `cudnn64_9.dll`，
通过 `os.add_dll_directory` 注册；无需另装 CUDA 运行时。

CLI 也可用 `--asr-model-path` 覆盖；环境变量 `BUAA_REC_ASR_MODEL_PATH` 优先级最高。

## 4. 两个环境坑（已绕过）

### 4.1 huggingface_hub 下载失败

本机 `huggingface_hub` 的 HTTP 解码层报：

```
TypeError: process() takes no keyword arguments
```

导致 `WhisperModel("small")` 无法自动下载。已改为**手动从 hf-mirror 下载**：

```
https://hf-mirror.com/api/models/Systran/faster-whisper-small
https://hf-mirror.com/Systran/faster-whisper-small/resolve/main/<file>
```

需要的文件：`config.json`、`model.bin`、`tokenizer.json`、`vocabulary.txt`。

### 4.2 PyAV 与 faster-whisper 不兼容

`faster_whisper.audio.decode_audio` 调用 `av.open(metadata_errors=...)`，
本机 PyAV 版本不支持。已绕过：

- 音频先经 ffmpeg 转成 16kHz 单声道 WAV；
- 用 `wave` + numpy 读取为 float32，直接传给 `model.transcribe`。

不再依赖 PyAV 解码。

## 5. 验证

用 Windows SAPI（Huihui zh-CN）合成：

> 同学们好，这节课我们学习计算机组成原理。

`FasterWhisperBackend` 输出：

```
[(0.0, 5.0, '同学们好,这节课我们学习计算机组成原理。')]
```

- 7.26 秒音频，CPU int8 约 7.5 秒（含模型加载）。
- 通过 `initial_prompt="以下是普通话的句子，请使用简体中文。"` 固定简体输出。

## 5.1 速度（60 秒真实课堂音频）

| 配置 | 耗时 | 相对实时 |
| --- | --- | --- |
| CPU int8，beam5 | 41.5s | 1.4× |
| GPU float16，beam5 | 12.1s | 5× |
| GPU float16，beam1 | 4.8s | 12.6× |
| GPU batched，batch16 | 4.5s | 13×，但有重复幻觉，弃用 |

完整 2.47 小时课堂（复用已提取的 `audio.wav`）：
**约 4–5 分钟**，输出 557 段 / 9606 字。

## 5.2 热词与幻觉

第一版给的是数学热词（极限/函数/导数…），结果：

- 末尾出现热词泄漏（"计划 函数 导数 积分…"）
- `CN1` / `CN2` 重复幻觉 13/19 次

改为**不带热词** + `condition_on_previous_text=false` +
`hallucination_silence_threshold=2.0` 后：

- 热词泄漏 0
- `CN1`/`CN2` 降到 1/2 次
- 仍有一定识别错误，交由后续 LLM 结合板书/PPT 修正

## 6. 使用

1. 重启 `buaa-rec web`。
2. 选择讲次 → 运行 → ASR 后端选 `faster-whisper` → 运行 `asr`（或全部阶段）。
3. 后端会读取 `data/asr.config.json`；模型只加载一次。

## 7. 注意

- C 盘空间紧张，模型必须放 D 盘；pip 安装时使用 `--no-cache-dir`。
- `small` 是速度/准确率折中；若需要更高准确率可换 `medium`
  （约 1.5 GB，CPU 明显更慢）。
- 真实课堂录音的 CER 尚未测量；当前只验证了合成语音。
