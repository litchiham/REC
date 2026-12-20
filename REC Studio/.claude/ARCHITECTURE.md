# ARCHITECTURE — BUAA-spec-REC

- Version: 0.1.0
- Status: Draft
- 上游文档：`.claude/spec.md`（定义"做什么"）
- 本文定义"怎么做"。与 SPEC 冲突时，SPEC 优先。

---

## 1. 设计约束

来自 SPEC §1.3 与 §7，架构上必须满足：

1. **只通过磁盘通信。** 处理阶段之间不共享内存对象，不互相 import。
2. **原始资源只读。** `raw/` 一旦写入，任何阶段不得修改或覆盖。
3. **可分阶段重跑。** 每个阶段幂等，输入不变则输出不变。
4. **本地优先。** 除用户授权的 LLM 调用外，不出网。
5. **不保管密码。** 只接受用户导入的会话（Cookie/Token）。
6. **可移植。** 包内引用一律相对路径。

---

## 2. 仓库布局

```
pyproject.toml
.gitignore
.claude/
  spec.md                    项目规格（P0 文档）
  memo.md                    进度与决策日志
  ARCHITECTURE.md            本文
  AGENTS.md                  AI 编程助手约束
  spoc-adapter-notes.md      SPOC 适配器：已知 / 未知 / 待侦查
  tmp-test-keys.md           本地测试凭据（git 忽略，勿提交）
src/buaa_rec/
  __init__.py
  __main__.py                python -m buaa_rec
  cli.py                     命令行入口
  core/
    errors.py                异常类型
    atomic.py                原子写
    models.py                数据模型
    manifest.py              manifest 读写
    layout.py                Lecture Package 目录
  acq/
    session.py               会话导入
    resolver.py              媒体地址解析接口
    downloader.py            断点续传下载器
    spoc.py                  SPOC 通用适配器（端点可配置）
  spoc_msa.py                classroom.msa + spoc.buaa 适配器（HAR 契约）
  spoc_crypto.py             SPOC 请求 param 的 AES-CBC 复现
  sso.py                     CAS 账号密码登录（密码不落盘；含 SPOC Token）
  media.py                   ffmpeg / ffprobe 封装
  asr.py                     ASR 阶段（可插拔后端）
  visual.py                  图像比较、去重、ROI 裁剪
  slides.py                  PPT 提取
  board.py                   板书提取
  timeline.py                时间轴
  llm.py                     教案生成（OpenAI 兼容，3 分钟分段）
  chapters.py                章节化教案（全局大纲 + 逐章讲解）
  render.py                  Markdown -> 离线 HTML
  pipeline.py                阶段编排
  webapi.py                  FastAPI 本地服务
tests/
web/                         Vite + React + TypeScript 前端
  package.json
  vite.config.ts
  src/App.tsx
  dist/                      构建产物（由 Python 服务托管）
```

约定：`core/` 不含业务；上层不得反向依赖下层；每个阶段对外只暴露一个 `run()` 或一个 CLI 子命令。

---

## 3. 用户数据目录

不在仓库内。由 `buaa-rec init --root <DIR>` 创建。

```
<root>/
  <course_id>/
    <lecture_id>/
      meta.json              课程/讲次元数据
      manifest.json          资源清单与阶段状态
      raw/                   Layer 1：原始资源（只读）
        teacher.mp4
        ppt.mp4
        audio.m4a
      transcript/            Layer 2：原始转录
        transcript.json
      slides/                Layer 2：PPT 提取
        slides.json
        s0001.png ...
      board/                 Layer 2：板书提取
        board.json
        b0001.png ...
      material/              Layer 3：教案
        material.md
        index.html
        assets/
```

`course_id` / `lecture_id` 经过 `sanitize_id()`：仅保留 `[A-Za-z0-9._-]`，其余替换为 `_`，禁止 `..`。

---

## 4. 包模型

对应 SPEC §6.1 的三层：

| 层 | 位置 | 可写方 | 说明 |
| --- | --- | --- | --- |
| Layer 1 | `raw/` | 仅 `acq` | 原始媒体，只写一次 |
| Layer 2 | `transcript/` `slides/` `board/` | 对应阶段 | 可独立检查、编辑、重跑 |
| Layer 3 | `material/` | `llm` + `render` | 用户主要阅读内容 |

**不变量**：任何阶段不得写入 `raw/`；`material/` 生成时只读 Layer 2 与 Layer 1。

---

## 5. Schema

所有 JSON 带 `schema_version`。读入时校验；版本不匹配时报错，不静默兼容。

### 5.1 `meta.json`

```json
{
  "schema_version": 1,
  "course": { "id": "cs101", "title": "计算机组成原理" },
  "lecture": {
    "id": "l01",
    "title": "第一讲 概述",
    "source": "spoc",
    "captured_at": "2026-12-03T23:30:00+08:00"
  },
  "language": "zh"
}
```

### 5.2 `manifest.json`

```json
{
  "schema_version": 1,
  "lecture_id": "l01",
  "updated_at": "2026-12-03T23:30:00+08:00",
  "streams": [
    {
      "role": "teacher",
      "path": "raw/teacher.mp4",
      "status": "complete",
      "size": 1048576,
      "sha256": "…",
      "fetched_at": "2026-12-03T23:30:00+08:00",
      "page_url": "https://spoc.buaa.edu.cn/…",
      "resolved_url": "https://…/teacher.mp4",
      "offset": 0.0,
      "duration": null,
      "attempts": 1
    }
  ],
  "stages": {
    "asr": { "status": "pending", "input_hash": null, "updated_at": null }
  }
}
```

规则：

- `role` ∈ `teacher | ppt | audio`。
- `status` ∈ `pending | downloading | complete | failed`。
- `resolved_url` **必须脱敏**：只保留 scheme + host + path，丢弃 query 与 fragment（可能含签名）。
- `offset` 单位为秒，是该流相对统一课程时间轴的偏移。
- `stages` 记录阶段状态与 `input_hash`，用于 SPEC TSK-08（只重跑受影响阶段）。

### 5.3 `transcript.json`

```json
{
  "schema_version": 1,
  "model": "sensevoice-small",
  "language": "zh",
  "audio": { "path": "raw/audio.m4a", "sha256": "…" },
  "segments": [
    { "start": 0.0, "end": 3.2, "text": "…", "confidence": 0.93 }
  ]
}
```

约束：`start/end` 一律为**原始媒体时间**；任何 VAD 或静音裁剪不得改变坐标（SPEC §5.2）。

### 5.3.1 `transcript.repaired.json`

`repair` 阶段的多模态派生转录；原始 `transcript.json` 永不修改。

```json
{
  "schema_version": 1,
  "source": "transcript/transcript.json",
  "source_sha256": "…",
  "board_sha256": "…",
  "model": "deepseek-chat",
  "prompt_version": "3",
  "workers": 8,
  "apply_uncertain": true,
  "stats": {"segments": 304, "frames": 95, "batches": 113,
            "changed": 225, "board_source": 96, "inferred_source": 78,
            "uncertain": 177, "confident": 127, "failed_batches": 0,
            "rejected_length": 36, "board_failed": 1},
  "items": [
    {"index": 9, "start": 365.58, "end": 375.0,
     "original": "韩束在以金融中心的描写……",
     "base": "函数在以金融中心的描写……",
     "repaired": "函数 f(z) 在以 z0 为中心的圆环域内的洛朗级数中……",
     "source": "board", "uncertain": false, "status": "changed",
     "board_text": "说明：函数 f(z) 在以 z0 为中心的圆环域内……"}
  ],
  "segments": [{"start": 0.0, "end": 3.2, "text": "…", "confidence": 0.93}]
}
```

`source_sha256` 必须与当前 `transcript.json` 一致，否则下游回退原文。
`board_sha256` 对应 `board/board.json`；板书变化会使缓存失效。
`source` ∈ `board | inferred | asr`；`uncertain=true` 表示模型自评不确定。
`text` 为 OpenCC `t2s` 后的简体文本；`start/end` 不变。

### 5.4 `slides.json`

```json
{
  "schema_version": 1,
  "stream": "raw/ppt.mp4",
  "slides": [
    {
      "id": "s0001",
      "path": "slides/s0001.png",
      "start": 12.0,
      "end": 45.0,
      "kind": "single",
      "parent": null
    }
  ]
}
```

`kind` ∈ `single | animation`；`parent` 指向被增补的上一状态（用于 SPEC PPT-03 的动画状态）。

### 5.5 `board.json`

```json
{
  "schema_version": 1,
  "stream": "raw/teacher.mp4",
  "rois": [
    { "id": "r1", "label": "left", "polygon": [[0.05, 0.1], [0.45, 0.1], [0.45, 0.8], [0.05, 0.8]] }
  ],
  "crops": [
    {
      "id": "b0001",
      "path": "board/b0001.png",
      "roi": "r1",
      "start": 100.0,
      "end": 130.0,
      "kind": "single",
      "sources": [{ "start": 100.0, "end": 130.0 }],
      "uncertain": false
    }
  ]
}
```

- `polygon` 为归一化坐标。
- `kind` ∈ `single | composite`。
- `composite` 必须填写 `sources`，且**不得**混入不同时期的内容（SPEC §5.4）。时间分层由多条 crop 表达，而不是空间融合。
- `uncertain=true` 表示图像不足以可靠识别。

### 5.6 `timeline.json`

```json
{
  "schema_version": 1,
  "events": [
    { "t": 12.0, "kind": "slide", "ref": "s0001" },
    { "t": 100.0, "kind": "board", "ref": "b0001" }
  ],
  "segments": [
    { "id": "seg0001", "start": 0.0, "end": 180.0, "refs": ["s0001", "b0001"] }
  ]
}
```

`t` 为统一课程时间轴的秒数，必须可映射回原始媒体（SPEC TML-01/02）。

---

## 6. 处理阶段

| 阶段 | 输入 | 输出 | 幂等键 | CLI |
| --- | --- | --- | --- | --- |
| `acq` | 会话 + 课程/讲次 | `raw/` + `manifest.json` | 目标文件 sha256 | `fetch` |
| `asr` | `raw/` 音轨 | `transcript/transcript.json` | 音频 sha256 + 模型名 | `asr` |
| `slides` | `raw/ppt.mp4` | `slides/` | 视频 sha256 + 参数 | `slides` |
| `board` | `raw/teacher.mp4` + ROI | `board/` | 视频 sha256 + ROI | `board` |
| `repair` | `transcript.json` + 板书截图 | `transcript/transcript.repaired.json` | 源转录 sha256 + board sha256 + prompt 版本 + 模型 | `run --stages repair` |
| `timeline` | Layer 2 产物 | `timeline.json` | 各输入 sha256 | `timeline` |
| `material` | `timeline.json` + 图像 | `material/material.md` | 输入 hash + prompt 版本 | `material` |
| `render` | `material.md` | `material/index.html` | md sha256 | `render` |

`material` 支持 `chapterized` 模式：先根据完整转录生成 `material/outline.json`，
再逐章生成自然讲解，并写 `material/provenance.json` 记录来源统计。
该模式固定使用 `deepseek-chat`（`deepseek-flash` 的 reasoning 会耗尽输出 token），
可由 `RunOptions.chapterized` / `chapter_model` 或 CLI `--chapterized` 开启。

`repair` 在 `board` 之后、`timeline` 之前运行：

1. 按时间给每个 ASR 片段选最近的可用投影帧（跳过过小的空白帧）。
2. 并发逐帧提取投影文字/公式，结果缓存在 `transcript/board_text.json`。
3. 以“投影原文 + 图像 + 原 ASR”为输入，并发逐段复原；按同一投影帧分组，
   每批最多 6 段，默认 8 个线程。
4. 写 `transcript/transcript.repaired.json`；保留 `source`（board/inferred/asr）
   与 `uncertain`，默认应用所有返回结果，可配置只应用确定结果。

投影帧或修复失败只标记该批失败；整体失败标记 `stages.repair = skipped`
或 `partial`，不阻塞后续阶段，下游自动回退原文。

规则：

- 阶段只写自己的输出目录；`raw/` 只由 `acq` 写。
- 阶段开始时把 `stages.<name>.status` 置为 `running`，成功置 `complete`，失败置 `failed`，并记录错误。
- 失败不删除已有有效产物。
- 重试次数有上限（默认 5），不得无限重试。

---

## 7. 原子性与恢复

1. 所有落盘先写同目录临时文件（`<name>.part` / `<name>.tmp-<pid>`），`flush` + `fsync` 后 `os.replace`。
2. `manifest.json` 最后写。
3. 中断后保留 `.part`，下次用 `Range` 续传。
4. 不完整的输出不得标记为 `complete`。
5. 进程异常退出后，`downloading` / `running` 状态在下次启动时视为可恢复，而不是成功。

---

## 8. 下载器（`acq/downloader.py`）

- 以 `Range: bytes=<offset>-` 续传；服务端返回 `206` 时追加。
- 服务端忽略 Range 返回 `200` 时，丢弃 `.part` 重新开始。
- `401/403/410`：调用 `refresh()` 重新解析地址后重试（对应签名 URL 过期）。
- `416`：若已下载字节数等于期望大小则判为完成，否则重启。
- 指数退避 + 最大尝试次数；每次尝试记录日志（不含凭据）。
- 完成后校验 `Content-Length` / `size` 与可选 `sha256`。
- 成功时 `os.replace(.part → 目标)`。

接口：

```python
downloader.download(
    ref: SourceRef,
    dest: Path,
    *,
    expected_size: int | None = None,
    expected_sha256: str | None = None,
    refresh: Callable[[], SourceRef] | None = None,
    progress: Callable[[int, int | None], None] | None = None,
) -> DownloadResult
```

---

## 9. Resolver 与会话

### 9.1 不做登录

程序**不接收、不存储、不提交用户密码**（SPEC §4.1、§7.4、§7.5）。

获取资源的唯一入口是用户提供的会话：

- Netscape 格式 `cookies.txt`
- JSON `{"name": "value"}`
- 原始 `Cookie` 头字符串

会话仅保存在用户指定路径，文件权限建议 `0600`；不得写入日志、不得进入导出包。

### 9.2 Resolver

媒体地址可能短期有效，因此下载器不直接持有 URL，而持有 `Resolver`：

```python
class Resolver(Protocol):
    def resolve(self, *, force_refresh: bool = False) -> SourceRef: ...

@dataclass(frozen=True)
class SourceRef:
    url: str
    headers: Mapping[str, str] = field(default_factory=dict)
    expires_at: float | None = None
    label: str = ""
```

实现：

- `StaticResolver`：直链（本地导入或已知 mp4）。
- `CallableResolver`：每次过期调用用户提供的函数重新解析（SPOC 适配器用）。
- 解析失败必须抛错并停止，**不得**尝试绕过加密或 DRM。

---

## 10. 安全边界

- 不在日志、异常信息、`manifest.json` 中出现 Cookie、密码、签名参数。
- 不执行 LLM 返回的代码或命令（SPEC §7.5）。
- 离线 HTML 导出禁用脚本，资源使用相对路径。
- Local WebUI（后续）只监听 `127.0.0.1`。
- 遇到 DRM / 明确禁止下载：停止并提示，不实现绕过。

---

## 11. Local WebUI

- 后端：`webapi.py`（FastAPI），只监听 `127.0.0.1`。
- 前端：`web/`（Vite + React + TypeScript），构建到 `web/dist`。
- 主界面只有两栏：**工作**（流程图）与**产物**（分组文件）。
  - 工作：7 个节点（下载 → 语音识别 → PPT 提取 → 板书提取 →
    时间轴 → 教案生成 → 渲染），节点显示状态；点击节点展开该步设置与运行。
  - 产物：按原始资源 / 转录 / PPT / 板书 / 时间轴 / 教案 / 元数据分组；
    图片显示缩略图；每组默认 12 项，可展开；教案可内嵌预览。
- 启动时恢复中断状态：`running` 且有产物 → `complete`，否则 `failed`。
- 一键运行（生产）：`buaa-rec web`，默认数据目录 `./data`，单进程托管 `web/dist`。
- 一键运行（开发）：`buaa-rec dev`，同时启动后端与 Vite；
  Vite 绑定 `127.0.0.1`，代理目标由 `VITE_API_TARGET` 传入。
- 只跑 `npm --prefix web run dev` 时**不会**启动后端，`/api` 会 `ECONNREFUSED`。

主要端点：

| Method | Path | 作用 |
| --- | --- | --- |
| GET | `/api/courses` | 课程列表（含讲次数） |
| GET | `/api/lectures?course=` | 讲次列表与阶段状态 |
| POST | `/api/lectures` | 新建讲次（multipart 上传教师流/PPT 流） |
| GET | `/api/lectures/{c}/{l}` | meta + manifest |
| GET | `/api/lectures/{c}/{l}/pkg/{path}` | 包内文件；支持 Range/206，视频可定位与拖动 |
| GET | `/api/lectures/{c}/{l}/frame?stream=&t=` | 抽帧（ROI 编辑） |
| GET/PUT | `/api/lectures/{c}/{l}/roi` | 读取/保存黑板 ROI |
| POST | `/api/lectures/{c}/{l}/run` | 启动阶段任务；`chapterized=true` 时 material 走章节化 |
| GET | `/api/tasks/{id}` | 任务状态 |
| GET/PUT | `/api/config` | 模型配置（Key 不回传） |
| POST | `/api/spoc/login` | 一次 CAS 登录同时取得课堂 Cookie 与 SPOC `Token`（密码不回传/不存储） |
| GET/PUT | `/api/spoc/session` | SPOC 会话状态/导入（不回传值；cURL 中的 `Token`/`RoleCode` 会被保留） |
| GET | `/api/spoc/semesters` | SPOC 学期列表（`xnxq`/`name`/`current`） |
| GET | `/api/spoc/courses?semester=` | 指定学期的 SPOC 选课列表（不猜课堂 ID） |
| GET | `/api/spoc/resolve?kcid=` | 按“课程直录播”链路解析课堂数字 `course_id`；无录播返回 `null` |
| GET | `/api/spoc/lectures?course=` | 平台讲次列表 |
| POST | `/api/spoc/import` | 创建讲次并后台下载双流（进度/速度） |
| DELETE | `/api/tasks/{id}` | 取消运行中的任务（下载/处理） |
| DELETE | `/api/lectures/{c}/{l}` | 删除整个讲次包 |

安全：`pkg` 路径经 `LecturePackage.path()` 校验，禁止越界；
配置文件权限 `0600`（POSIX）；API Key 只存本地。
`spoc_session.json` 保存 cookies、headers 与 `refresh_token`；Token 过期时自动调用
`/spocnewht/sys/refreshToken` 并写回，不记录 Token、签名或用户姓名。

## 12. 版本与兼容

- `schema_version` 为整数，只在破坏性变更时递增。
- 读取未知版本时：报错并提示升级，不猜测字段。
- Prompt 版本单独记录在 `material` 产物中（SPEC §7.7）。
