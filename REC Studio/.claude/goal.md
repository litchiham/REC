# GOAL — 从下载闭环到完整教案

- 制定：2026-12-03
- 依据：`.claude/spec.md` + `.claude/ARCHITECTURE.md`
- 状态：本地闭环已贯通到完整教案（v2：52k 字、186 公式、342 引用、0 不确定）；
  教案支持 LLM 补全、上下文连贯、图片/视频页内全屏悬浮、视频 Range 定位；
  下载支持进度/速度/停止/删除，所有处理阶段均有进度；
  WebUI 工作流程图 + 产物两栏、SPOC 导入、CAS 登录、GPU/CPU ASR、状态恢复均已实现；
  真实 SSO 验证、PDF、板书合成、云端 STT（可选）为待办

## 1. 总目标

把本地录播（教师流 + PPT 流 + 可选音频）自动转换为
可离线阅读的 Markdown / HTML 教案，覆盖 SPEC 的 P0 主链路：

```
raw/ → transcript → slides + board → timeline → material → render
```

CLI 优先；**Local WebUI 是 DoD 的一部分，不得省略**。
前端使用 **Vite + React + TypeScript**，构建产物由本地 Python 服务托管，
不依赖公网。每一阶段独立可跑、可验收、可重跑。

## 2. 对 SPEC 的实现取舍

1. **不做自动登录**，只接受导入会话（已改 `spec.md`）。
2. **HLS**：真实课程若为 `.m3u8`，先明确拒绝并报告；不静默降级。
3. **板书自动 ROI**：默认手动 ROI，自动检测作为可选增强。
4. **板书多帧合成**：只允许"同一时间窗口、同一 ROI、无擦除事件"的中值合成，
   且必须在 `sources` 中记录；不做跨时期空间融合（SPEC §5.4）。
5. **教案生成**：分段结构化抽取 + 确定性合并，不做递归摘要（SPEC LLM-10）。
6. **WebUI**：FastAPI + Vite/React/TypeScript；构建产物随包分发，离线可用。
7. **PDF 导出**：P1，依赖不可用时明确提示，不伪造成功。

## 3. 阶段与验收

| 阶段 | 输入 | 输出 | 验收 |
| --- | --- | --- | --- |
| `acq` | 会话 + URL | `raw/` | 已完成（25 测试） |
| `asr` | 音轨 | `transcript/transcript.json` | 时间戳单调、可回映、原始时间不变 |
| `slides` | `raw/ppt.mp4` | `slides/slides.json` + PNG | 去重后帧数可人工比对；动画状态保留 |
| `board` | `raw/teacher.mp4` + ROI | `board/board.json` + PNG | ROI 裁剪正确；擦除前后分版本 |
| `timeline` | Layer 2 | `timeline.json` | 每个事件可映射回原始媒体 |
| `material` | timeline + 图像 | `material/material.md` | 公式、引用、AI 补充标记齐全 |
| `render` | md | `material/index.html` | 离线可开；引用 100% 有效 |
| `run` | 包 | 全链路 | 断点续跑；失败不标成功 |
| `web` | 数据目录 | Local WebUI | 列表、阶段运行、ROI 编辑、教案阅读、文件查看、模型配置 |

## 4. 完成定义（DoD）

- 所有阶段有测试；不依赖网络与真实凭据。
- `python -m pytest -q` 全绿。
- 一条命令可从本地包跑到 HTML：`buaa-rec run <package>`。
- 中途 Ctrl+C 后重跑可续；已完成阶段不重复执行。
- 文档同步：`ARCHITECTURE.md` 的 Schema 与阶段表、`memo.md` 的进度。

## 5. 非目标（本轮不做）

- SPOC 真实接口的现场验证（需要用户会话）。
- GPU 推理、模型训练、LoRA。
- 多机同步、中央服务器。
- 完整 PDF 排版（依赖可用时再做）。
- 前端框架与构建工具。

## 6. 实现顺序

1. 依赖探测与能力降级策略
2. `asr`（可插拔后端，测试用 stub）
3. `slides`（ffmpeg 抽帧 + 去重）
4. `board`（ROI 裁剪 + 同窗口合成）
5. `timeline`
6. `material`（OpenAI 兼容客户端，mock 测试）
7. `render`（Markdown + 离线 HTML 清洗）
8. `run` 编排与断点续跑
9. FastAPI 本地服务（`webapi.py`）
10. Vite + React + TypeScript 前端（`web/`），构建产物 `web/dist`
11. 文档与最终验收
