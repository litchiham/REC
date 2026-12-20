# MEMO — 进度与决策日志

追加式记录。最新的在最上面。

---

## 2026-12-04 — 课程名称 + 单讲删除

### 课程名称

- 导入时从 `get-sub-info` 的 `course_title` 写入 `meta.course.title`。
- 已回填：`153306` → 基础物理学B(2)；`154794` → 复变函数与积分变换。
- 侧栏显示课程名称，ID 只作 tooltip/次要信息。

### 删除讲次

- 后端：`DELETE /api/lectures/{c}/{l}`；有任务运行时返回 409。
- 前端：讲次标题旁常驻「删除讲次」；「下载资源」节点内也有入口。
- 多选/批量删除暂不做（按用户要求）。

### 测试

- 70 passed。

---

## 2026-12-04 — 全屏悬浮、视频 Range、下载控制、全阶段进度

### 图片 / 视频

- 引用 🔗 与时间戳都改为页内**全屏悬浮层**，不再新开标签页。
- 关闭后清除 `src` 与悬浮状态，不再残留。
- 视频使用 Range/206：`#t=180` 实测跳到 182s，`seekable=[0, 8904.2]`，可拖动。
- 行内 `\(...\)` 公式先隔离为 `$...$` 并做 HTML 转义，解决 `<` 被当成标签的问题。

### 下载

- 进度 + 速度：实测 `304.0 / 2145.1 MB，29.1 MB/s`。
- 停止：`DELETE /api/tasks/{id}` 触发 `DownloadCancelled`，任务为 `cancelled`。
- 删除：`DELETE /api/lectures/{c}/{l}`，删除整包目录。
- 前端：工作流「下载资源」节点提供「删除讲次」；运行时提供「取消」。

### 全阶段进度

- `pipeline` 为每个阶段接进度回调：
  - slides：抽帧 → 去重 N 帧 → 提取 i/n（百分比）
  - board：抽帧 → ROI 去重 → 裁剪 i/n
  - timeline：已生成 N 段
  - material：i/total 段
  - render：渲染中/完成
- 前端全局进度横幅对任意 tab 可见。

### 测试

- 70 passed，新增下载取消、删除讲次测试。

---

## 2026-12-04 — 教案 v2：补全、连贯、图标引用、视频定位

### 提示词 v2

- 禁止输出"不确定/无法确认/表述不清"；要求结合原始图片、上下文、学科知识补全。
- 仅教师明确提到的作业/考试范围用 `notice` 标记。
- 每段带"上文结尾"上下文，要求延续知识脉络、不重复。
- 公式必须完整闭合；不完整时单独调用 LLM 修复。
- JSON 解析失败自动重试一次；仍失败则保留原始转录，不写"整理失败"。

### 渲染

- `\(...\)` / `\[...\]` 先隔离为 `$...$` / `$$...$$`，再做 HTML 转义，避免 `<` 被当成标签。
- 引用改为 🔗 小图标，点击/悬停弹出原图；同一段重复引用只显示一次。
- 时间戳变成小链接，不再占据章节标题；TOC 可折叠滚动。
- 作业/考试范围用 📌 标记。

### 视频定位

- 包文件接口改为支持 `Range` / `206`；此前 `FileResponse` 不支持 Range，浏览器无法 seek。
- 实测：`#t=180` 跳到 187.5s，手动 seek 到 300s 成功，`seekable=[0, 8904.2]`。

### v2 结果

- 52,156 字、186 个公式、342 处图标引用、7 处作业/考试标记、84 个章节。
- `不确定/无法确认/表述不清`：0；失败段：0。
- 68 passed。

---

## 2026-12-04 — 第一份完整教案（洛朗级数）

### 结果

- 课程 `154794` / 讲次 `6025938`（复变函数，洛朗级数）
- `timeline → material → render` 全部 `complete`
- 50 个时间分段，LLM 全部成功
- 教案：61356 字、211 个公式、307 处引用、121 个小节、0 失败
- 离线 HTML 0.11 MB，KaTeX 正常渲染

### LLM 的作用

- 从板书图正确提取洛朗级数定理、系数公式、例题
- 对语音里的乱码（CN1/CN2 等）标记"无法确认"
- 每条内容带 `board:br1_xxxx` 引用，可追溯到板书原图

### 修复

1. 失败段缓存：`llm.run` 不再复用 `failed` 的缓存，下次自动重试。
2. 不完整 LaTeX（如 `\left(` 未闭合）：不再放进 `$$`，
   改为"⚠️ 公式可能不完整"并保留原文；KaTeX 设 `throwOnError:false`。
3. 目录过长：TOC 改为可折叠 + `max-height:45vh` 滚动。

### 耗时

- 50 段 DeepSeek 调用约 15 分钟；缓存后重跑只需几秒。
- ASR 已缓存，重跑材料不再重新识别。

---

## 2026-12-04 — 工作/产物两栏 + 流程图

### 界面

- 主区域只有 **工作** 与 **产物** 两栏。
- 工作：7 步流程图（下载 → 语音识别 → PPT → 板书 → 时间轴 → 教案 → 渲染）。
  - 每个节点显示状态（complete / running / failed / pending / skipped）。
  - 点击节点，下方展开该步设置：
    - 语音识别：后端选择（faster-whisper / funasr / stub）
    - PPT：采样 FPS
    - 板书：抽帧时间、ROI 拖拽、运行
    - 时间轴：分段秒数
    - 教案：LLM Base URL / Model / Key、最多分段
    - 渲染：运行 + 打开教案
  - 单流课程没有 PPT 流时，PPT 节点显示 `skipped`。
- 产物：按原始资源 / 转录 / PPT / 板书 / 时间轴 / 教案 / 元数据分组；
  图片缩略图，每组默认 12 项，按需展开（板书 365 项不会一次渲染）；教案 iframe 预览。

### 状态恢复

- 启动时扫描 manifest：`running` 且有产物 → `complete`；
  无产物 → `failed`（"上次运行中断"）。
- 解决进程退出后流程图显示"假的 running"。

### 验证

- 浏览器实测：流程图、节点设置、ASR 进度、产物缩略图与分组展开。
- 64 passed。

### 发现

- 板书图显示课程内容是**洛朗级数**（复变函数），此前猜的"极限/导数"热词不对，
  已移除热词；ASR 文本错误交给 LLM 结合板书修正。

---

## 2026-12-04 — ASR 提速 + 前端进度

### 速度

- `device="auto"`：优先 CUDA float16；模型加载或推理失败都自动回退 CPU int8。
- 复用 `torch/lib` 的 cuBLAS/cuDNN，不需要额外 CUDA 运行时。
- `beam_size=1`。
- 60 秒真实课堂音频：CPU 41.5s，GPU beam5 12.1s，GPU beam1 4.8s。
- 完整 2.47 小时：**约 4–5 分钟**，557 段 / 9606 字。
- batched 推理虽快 0.3s，但有重复幻觉，弃用。

### 幻觉

- 第一版数学热词导致泄漏（末尾出现"计划 函数 导数…"）与 CN1/CN2 重复。
- 改为无热词 + `condition_on_previous_text=false` +
  `hallucination_silence_threshold=2.0`；热词泄漏 0，CN1/CN2 降到 1/2。

### 前端进度

- 后端任务状态新增 `progress`：阶段、当前段/总段、已处理秒/总秒、百分比、说明。
- `pipeline` 负责阶段级上报；ASR 每 25 段上报一次；LLM 每段上报。
- 前端：任意 tab 顶部都有全局进度横幅；运行面板显示进度条、阶段名、
  "已识别 N 段，约 X 秒"、百分比。任务完成显示"已完成"。
- 浏览器实测：175 段 → 375 段 → 525 段，进度条持续更新，最后 `complete`。

### 测试

- 62 passed，含 GPU 失败回退 CPU 的单元测试。

### 第三方 STT 结论

本地 GPU 已足够（2.5 小时约 5 分钟），不引入云端。
云端仅在无 GPU 时作为显式 opt-in：阿里 Paraformer/Fun-ASR 约
¥0.29–0.79/小时；腾讯约 ¥1.75–2.4/小时；Groq 约 $0.04/小时（海外）。

---

## 2026-12-04 — ASR 本地部署

### 安装与模型

- `faster-whisper 1.2.1`（CPU，int8）
- 模型 `Systran/faster-whisper-small`，放在 `D:\buaa_asr_models\faster-whisper-small`
- 配置 `data/asr.config.json`（local，已 gitignore）

### 绕过的问题

1. `huggingface_hub` 下载报 `process() takes no keyword arguments`；
   改为从 hf-mirror 手动下载模型文件。
2. faster-whisper 与 PyAV 不兼容（`metadata_errors`）；
   改为 ffmpeg 转 16k WAV + wave/numpy 直读，不再依赖 PyAV。

### 验证

- 中文合成语音："同学们好,这节课我们学习计算机组成原理。" 正确识别，
  带时间戳；`initial_prompt` 固定简体输出。
- 61 passed。

### 注意

- 只验证了合成语音；真实课堂 CER 未测。
- `small` 模型；更高准确率需 `medium`（更慢）。
- 详见 `.claude/asr-notes.md`。

---

## 2026-12-04 — CAS 账号密码登录

### 实现

- `sso.py`：`casapi` → `sso.buaa.edu.cn/login` → 提交
  `username/password/execution/_eventId`，保存 Cookie。
- 密码只在内存中用于一次 POST，不落盘、不写日志。
- 检测到验证码或二次验证即抛 `SsoCaptchaRequired`，不做绕过。
- WebAPI：`POST /api/spoc/login`。
- 前端：SPOC tab 增加「方式一：账号密码登录」。
- `tenant-id` 取自 `spoc.config.json`，默认 `21`。

### 修复

- 浏览器导入时出现 `[WinError 5] 拒绝访问`：
  导入任务写 `meta.json` 时，前端详情请求正在读同一文件，Windows 上
  `os.replace` 失败。已在 `core/atomic.py` 对 `PermissionError` 重试。

### 验证

- 52 passed（含 CAS 登录、WebAPI、原子写重试）。
- 浏览器 + mock CAS：账号密码登录 → 会话已配置 → 列讲次 → 导入双流成功。

### 未验证

- 真实 SSO 登录（可能有验证码/二次验证；检测到即停止）。
- 真实登录后的 Cookie/token 形态是否足够调用业务接口。

---

## 2026-12-04 — SPOC 导入（HAR 驱动，TDD）

### 真实契约

- 目录：`yjapi.msa.buaa.edu.cn/courseapi/v2/course/catalogue?course_id=`
- 单讲：`classroom.msa.buaa.edu.cn/courseapi/v3/portal-home-setting/get-sub-info?course_id=&sub_id=`
- 媒体：`resource.msa.buaa.edu.cn/play/.../*.mp4`，直链，Range 206
- 会话头：`username`、`tenant-id`
- 详见 `.claude/spoc-adapter-notes.md` 与 `.claude/tdd/spoc-import.tdd.md`

### 已实现

- `spoc_msa.py`：目录/单讲解析、客户端、会话持久化、讲次导入
- CLI：`spoc list --course`、`spoc import --course --lecture`
- WebAPI：`/api/spoc/session`、`/api/spoc/lectures`、`/api/spoc/import`
- 前端：新建面板默认「从 SPOC 导入」，本地导入为第二 tab
- 会话保存到 `<root>/spoc_session.json`（0600，不入库）
- 会话支持粘贴 Chrome「Copy as cURL」，自动提取 Cookie / username / tenant-id
- 手动填写 Cookie/Headers 收进「或手动填写」折叠区

### 验证

- 46 passed（含 SPOC 解析、导入、WebAPI、CLI、cURL 解析）
- 浏览器 + mock SPOC：cURL 粘贴 → 会话已配置 → 列出 2 讲 → 导入 → 双流 `complete`
- RED/GREEN 证据：`.claude/tdd/spoc-import.tdd.md`

### 未验证

- 真实会话是否足够（Cookie/Headers）
- 媒体是否强制要求 `clientUUID` / `t`
- 抓包目录已加入 `.gitignore`（含 Cookie/token）

---

## 2026-12-04 — 课程/讲次两级 + 真实浏览器全流程

### 变更

- WebUI 改为 **课程 → 讲次** 两级导航；空状态分别为"还没有课程"与"该课程还没有讲次"。
- 新增 `GET /api/courses`、`POST /api/lectures`（multipart 上传教师流/PPT 流）。
- 前端新增"新建讲次"表单（课程/讲次 ID、标题、两个视频文件）。

### 真实浏览器验证（生产模式，`buaa-rec web`）

1. 空状态显示"还没有课程"。
2. 新建讲次：上传 `teacher.mp4` / `ppt.mp4` → 侧栏出现课程与讲次。
3. 概览：teacher / ppt 均为 `complete`，大小正确。
4. 运行 `slides` → `complete`，文件页出现 `slides/s0001.png` 等。
5. 黑板 ROI：帧图加载，拖拽画框，保存 → 表格出现 `r1` 与正确多边形。
6. 运行 `board` → `complete`，出现 `board/board.json` 与 crop。
7. 配置 mock LLM → `timeline` → `material` → `render` 全部 `complete`。
8. 教案 iframe 正常显示 TOC、引用块、`E=mc^2`（KaTeX）。

### 本轮发现并修复的 bug

1. ROI 保存前后端字段不一致（前端 `polygon`，后端只收 `box`）→ 422。
   后端现在同时接受 `box` 与 `polygon`。
2. 帧时间默认 60 秒，短视频直接 500。默认改为 0，切换讲次重置。
3. 渲染前把 `>` 也转义，导致 Markdown 引用块显示成字面 `>`。
   现在只转义 `&` 与 `<`，仍能阻止 HTML 注入。

测试：33 passed。

---

## 2026-12-03（夜间续）— L2–L4 + WebUI

### 已完成

- `asr.py`：可插拔后端（faster-whisper / funasr / command / stub），
  本地执行，时间戳单调校验。
- `visual.py`：dHash + 像素差 + 稳定性过滤；`slides.py` / `board.py` 抽帧去重。
- `timeline.py`：语音/PPT/板书统一时间轴，按 offset 映射。
- `llm.py`：OpenAI 兼容客户端；分段结构化抽取 + 确定性合并；
  分段结果缓存；失败段保留不确定标记，不伪造。
- `render.py`：Markdown → 离线 HTML；KaTeX 资源来自 `web/node_modules`；
  HTML 先转义再做 Markdown，移除 `javascript:` 链接。
- `pipeline.py`：阶段编排，单阶段失败标记 `failed`，可断点重跑。
- `cli.py`：新增 `asr/slides/board/roi/timeline/material/render/run/web`。
- `webapi.py`：FastAPI 本地服务，路径越界校验，API Key 不回传。
- `web/`：Vite + React + TypeScript；概览、运行、ROI 拖拽、教案 iframe、
  文件、模型配置；构建产物 `web/dist`。
- 测试：32 项全过，含合成视频端到端与真实 uvicorn 请求。

### 运行

```powershell
$env:PYTHONPATH="src"
python -m buaa_rec --root .\data new --course cs101 --lecture l01 `
  --teacher .\teacher.mp4 --ppt .\ppt.mp4
python -m buaa_rec --root .\data fetch .\data\cs101\l01
python -m buaa_rec --root .\data roi set .\data\cs101\l01 --id r1 --box 0.05,0.1,0.45,0.8
python -m buaa_rec --root .\data run .\data\cs101\l01 --backend faster-whisper `
  --api-key $env:BUAA_REC_API_KEY
python -m buaa_rec --root .\data web --port 8765
```

前端开发：`npm --prefix web run dev`；构建：`npm --prefix web run build`。

### 已知限制

- ASR 模型未在本机安装，真实转录需 `pip install faster-whisper` 或 `funasr`。
- KaTeX 离线资源依赖 `web/node_modules/katex/dist`；未安装前端依赖时
  公式以原始 TeX 呈现并保留 `$...$`。
- 板书合成分支尚未启用，当前为单帧裁剪 + 时间分层。
- PDF 导出未实现（P1）。
- SPOC 端点仍需真实会话回填。

### 一键运行（2026-12-04 补）

```powershell
python -m buaa_rec web          # 生产：单进程，默认 ./data
python -m buaa_rec dev          # 开发：后端 + Vite 一起起
```

修复的两个问题：

1. `web/dev` 原先强制要求 `--root`，而 `--root` 是全局参数、必须在子命令前，
   `dev --port ...` 会直接退出。现在 Web 入口默认 `./data`。
2. Vite 默认绑 `localhost`（IPv6 `::1`），`127.0.0.1` 连不上。
   现在 `server.host = "127.0.0.1"`，代理目标可由 `VITE_API_TARGET` 覆盖。

已实测：
- `dev`：Vite `5199` 的 `/api/health` 经代理返回 `{"ok":true}`，首页 200，后端 8799 可达。
- `web`：首页 200，`/api/health` ok，`/api/lectures` 返回空列表。

### 剩余（P1 / 待验证）

- SPOC 现场验证：需要用户会话与一次抓包，回填 `spoc.config.json`。
- HLS：若真实课程是 `.m3u8`，补下载器分片分支。
- PDF 导出、板书多帧合成、批量队列、转写/板书人工编辑、全文检索、费用上限。
- ASR 真实模型未安装；测试使用 stub 后端。
- 分发打包：`web/dist` 目前依赖仓库结构，尚未打进 wheel。

---

## 2026-12-03

### 决策

1. **先做下载闭环（L1），其余后置。**
   下载是 ASR / 视觉 / LLM 的前提，也是唯一能在没有下游依赖时完整验收的一环。

2. **移除"自动登录"，改为会话导入。**
   程序不接收、不存储密码。用户手动登录后导入 Cookie/Token。
   理由：降低安全责任、规避统一身份认证的验证码/2FA、符合 SPEC §7.4。

3. **阶段之间只通过磁盘包通信。**
   每阶段只读写自己的输出目录，可单独重跑、单独替换。

4. **所有文档（含 `spec.md`、`memo.md`、测试凭据）集中到 `.claude/`。**
   根目录只保留 `pyproject.toml`、`.gitignore` 与源码/测试目录。

5. **SPOC 适配器端点可配置，未知即失败。**
   未拿到真实接口前不猜测请求路径；下载器只依赖 `Resolver` 接口。

### 已完成

- 项目结构初始化：`src/buaa_rec/`、`tests/`、`.claude/`。
- `.claude/ARCHITECTURE.md`：目录布局、包模型、六份 Schema、阶段与恢复语义。
- `.claude/AGENTS.md`：AI 助手硬规则。
- `.claude/spoc-adapter-notes.md`：公开前端已知信息、待验证清单、配置草案。
- `core`：原子写、数据模型、manifest 读写、包目录。
- `acq`：会话导入、Resolver、断点续传下载器、SPOC 适配器骨架。
- CLI：`init / new / fetch / verify / ls / show`。
- 测试：25 项全部通过（`python -m pytest -q`）。

### 实现中发现的 bug

服务器声明 `Content-Length` 但提前断连时，urllib3 2.x 不报错，
下载器会把截断文件当成功。已在 `_stream()` 增加
`written < total` 检查，触发重试。对应测试 `test_resume_after_connection_drop`。

### 运行方式

```powershell
$env:PYTHONPATH="src"
python -m buaa_rec --root .\data new --course cs101 --lecture l01 --teacher "https://host/lecture.mp4"
python -m buaa_rec --root .\data fetch .\data\cs101\l01
python -m buaa_rec --root .\data verify .\data\cs101\l01
```

或 `pip install -e .` 后直接使用 `buaa-rec`。

### 当前能力边界

- 直链 mp4/m4a/mp3 等：可用。
- `.m3u8`（HLS）：明确拒绝，不静默下载成文件。
- SPOC 页面 URL：需要 `spoc.config.json` 填端点，未填时抛 `NotConfigured`。
- 本地链路：ASR → PPT/板书 → 时间轴 → 教案 → HTML：已实现并有端到端测试。
- WebUI：列表、运行、ROI 拖拽、教案阅读、文件、模型配置：已实现。
- 未做：PDF 导出、板书多帧合成、GPU 优化、SPOC 现场验证。

### 待验证（需要真实会话，明早由用户完成）

1. SPOC 登录方式（是否统一身份认证 / 验证码）。
2. 媒体 URL 是否签名、有效期。
3. 课程 / 讲次 / 播放地址接口路径与字段名 → 填 `spoc.config.json`。
4. 双流（教师流 / PPT 流）实际格式与分辨率（SPEC §10 的 Open Question 2、4）。

### 风险

- `tmp-test-keys.md` 含明文凭据，已加入 `.gitignore`，**不要提交**；建议轮换 API Key 并删除密码。
- `acq` 的 URL 解析层未经真实接口验证；其余部分（续传、原子写、manifest）已测试。
- 若媒体为加密流/DRM，按 SPEC 约束停止，不做绕过。

### 下一步

1. 用户按 `.claude/spoc-adapter-notes.md` §5 抓一次真实请求，回填 `spoc.config.json`。
2. 用真实课程跑通 `new → fetch → verify`。
3. 再决定 L2（ASR）的实现选型。

## 2026-12-04 学期课程与课堂录像解析（修正）

- 课程列表改为按 SPOC 学期加载：`queryXnxq` + `queryListByPage`（AES param）。
- 2026 秋季 19 门，与 SPOC 页面一致；学期可切换（如 2025 秋季 18 门）。
- **不要**用 classroom `account-profile/study` 判断录像：它只有 7 门且跨学期；
  同一门课还可能有多个教学班。
- 点击课程时走“课程直录播”链路解析 `course_id`：
  `lbsp/queryRwhList` → `yun/getHxyTimestampAndSignature2` → `ktsl_url` 302。
- 实测：理论力学 152246（32 讲）；复变函数 155782（周五班，14 讲），
  而不是 study 列表里的 154794（周四班）。
- Token 约 30 分钟过期：接入 `/sys/refreshToken`，`spoc_session.json` 保存
  `refresh_token`，刷新后写回。
- 测试全绿；浏览器实测通过。

## 2026-12-04 行内公式与 PPT 选帧

- 根因：LLM 的 `formula` 偶尔自带 `$...$`，llm.py 又包一层 `$$...$$`，
  KaTeX 报 `Can't use function '$' in math mode`。
- 修复：llm.py 去掉 formula 外层 `$`/`$$`/`\[`/`\(`；render 先 stash
  `$...$`/`$$...$$` 并剥离嵌套定界符；init.js 修正 `\(` 的 JS 转义；
  prompt v3 要求正文行内公式必须用 `\(...\)`。
- LLM 常返回未转义 LaTeX 反斜杠，导致 JSON `Invalid \escape`：
  `_parse_json` 增加容错，避免回退成纯转录。
- PPT：slides 取 `FrameState.representative`（状态内最后一个稳定帧），
  不再取 `state.start`。单段预览验证：9 个 KaTeX、0 错误、0 裸 LaTeX。
- LLM 可以做候选帧语义选择，但逐条动画用最后稳定帧更省；需要时再加
  可选的 LLM 选帧开关。
- 全量 50 段尚未重跑；单段预览通过（预览包在 data/_preview/）。

## 2026-12-04 章节化试点与老师语音贡献

- 现有 3 分钟分段导致 154794 出现 84 个标题、342 个板书引用、59 处 AI 补充，主线弱。
- 章节化试点（`data/_preview/154794/6025938`）：全局大纲 + 9 章 / 29 节 /
  90 个 point，生成约 98 秒。
- 来源核对：老师原话可逐字核对 7/90（约 8%），板书/图片 64，AI 19，
  声称来自老师但未核对 6。渲染 587 个 KaTeX、0 错误、0 裸 LaTeX。
- 转录诊断：2.47h 只有 9606 字（约 1.1 字/秒）；>40s 的 41 段占 52% 时长
  却只有 1279 字。长段不是静音（平均 -19dB），而是稀疏语音/环境声；
  beam5+condition_on_previous_text=True 反而输出初始 prompt，vad_filter=False
  会重复。问题不是切片太小，单靠调 ASR 参数不能解决。
- 文案规则：普通讲解直接采纳老师意思、自然融入，不写“老师说”；
  重点/易错/考试/作业保留“老师提醒/老师强调”。来源统计只写
  `provenance.json`，不在正文逐句挂来源徽章。
- 尚未接入正式 pipeline/CLI/WebUI；试点预览：http://127.0.0.1:8781/index.html

## 2026-12-04 ASR 长段漏识别修复

- 根因不是切片太小：旧转录 2.47h 只有 9606 字；>40s 的 41 段占 52% 时长
  却只有 1279 字。同一段 6 分钟旧转录 46 字，30s 分块后 335 字（7.3×）。
- `FasterWhisperBackend` 增加 `chunk_seconds=30` 分块识别，逐块
  `vad_filter` 并按 `no_speech_prob/avg_logprob/compression_ratio` 过滤；
  同时过滤首块 prompt 泄漏。配置写入 `asr.config.json`。
- 154794 全量重跑（约 8.6 分钟）：旧 557 段/9606 字/1.12 字每秒，
  新 304 段/8917 字/2.94 字每秒；>40s 长段 41→0。
- 总字数没有增加：旧转录在长静音段里有幻觉/重复，新转录更密但精度仍受
  29.6kbps AAC 音频限制。章节化“老师原话可核对”从 7/90（8%）升到
  12/86（14%），有提升但不是根治。
- 旧转录备份：`transcript.json.v1.bak`。
- 下一步若继续提质：换 large-v3 / 中文专用 ASR，或先做音频降噪；
  单纯调 VAD/beam 已证明不够。

## 2026-12-04 章节化 v2：自然讲解结构

- 反馈：每章强制“易错点/本节思路/与前后联系/本章小结”很机械。
- schema 改为 `intro + sections + 可选 summary`，移除必填的
  why/pitfalls/connections/chapter_summary；普通讲解自然融入，只有老师
  明确提醒的重点/易错/考试/作业才写“老师提醒/老师强调”。
- v2 试点：11 章 / 35 节 / 100 个 point；老师原话可核对 28/100（28%），
  图片 60，AI 12，未核对 10；渲染 641 个 KaTeX、0 错误、0 裸 LaTeX；
  “易错点/本节思路/本章小结”机械标题均为 0。
- 仍有事实错误：第 2 章导语把例题中心说成“以3为心”（实际以2为心），
  说明还需要事实校验/人工复核。
- 仍未接入正式 pipeline；预览在 http://127.0.0.1:8781/index.html

## 2026-12-04 章节化接入正式流程

- `pipeline.RunOptions` 增加 `chapterized` / `chapter_model`；material 阶段可选
  `chapters.run_chapterized`，默认仍走原 `llm.run`。
- `POST /api/lectures/{c}/{l}/run` 增加 `chapterized` 字段；WebUI 教案节点增加
  “章节化讲解（推荐）”开关，默认开启；固定使用 `deepseek-chat`。
- CLI：`material --chapterized`、`run --chapterized --chapter-model`。
- 章节化完成时写 `manifest.stages.material = {status: complete, chapterized: true}`。
- 实测（154794，WebAPI material+render）：11 章、0 个“易错点/本节思路/本章小结”
  机械标题、3 处“老师提醒”；manifest chapterized=true；pytest 与前端构建全绿。

## 2026-12-04 一键 Build

- WebUI 工作页新增显眼 Build 栏：显示 ASR 后端、分段、章节化、API Key 状态。
- Build 按状态编排：ASR/PPT/板书未完成才跑；时间轴、教案、渲染每次重建。
- ASR 后端默认改为 `faster-whisper`，避免“全部阶段”因默认跳过而缺转录。
- 各节点仍保留单独运行按钮，便于调试。

## 2026-12-04 Build 预检与板书静默跳过修复

- 根因：`pipeline` 的 board 阶段在缺少 ROI/教师流时直接返回 skipped，
  不写 manifest，UI 看起来像“没提取”。包 152714/6064110 的 roi.json
  时间晚于 manifest，说明 Build 时 ROI 尚未保存，板书被静默跳过。
- 修复：board 跳过时写入 `manifest.stages.board = {status: skipped,
  error: 原因}`；UI 在板书设置里显示原因。
- Build 前增加预检弹窗：缺 ROI、缺 API Key、未选 ASR 后端时列出问题；
  用户可选“去设置”或“跳过此项”，全部处理后才能开始，不再静默跳过。
- Build 阶段编排尊重显式跳过；板书在“有教师流且未完成”时重跑，
  即使之前因缺 ROI 被跳过。
- UI 风格按用户提供的样图提取：蓝紫主色、浅渐变底、白卡片、12px 圆角、
  轻阴影、胶囊状态；无插画、无课程分类；状态文本改中文。
- pytest 全绿，前端构建通过。

## 2026-12-05 书架入口与引导式构建

- 默认入口改为书架：已有讲次直接打开教案，不要求登录；书架卡片可继续构建。
- “新建构建”进入 5 步向导：登录 → 选学期/课程/讲次 → 预览/ROI/参数 →
  确认 → 下载并构建。
- 登录步骤识别已保存会话，可跳过或重新登录；选课按学期加载，课程解析课堂
  ID 后列讲次，无录播讲次禁用。
- 第 3 步用课程缩略图做预览与黑板 ROI；未框选时必须显式勾选跳过板书。
- 第 4 步确认后先调用 `/api/spoc/import` 下载，下载完成后由前端保存 ROI
  并调用 `/api/lectures/{c}/{l}/run` 执行 asr/slides/board/timeline/material/render。
- 已知边界：第 3 步目前用缩略图而非远程视频抽帧；构建链由前端轮询驱动，
  向导页关闭后不会自动接续处理。后续可补“远程抽帧”和“后端一体化 build”。
- 验证时 spoc.buaa.edu.cn 的 queryXnxq 出现 SSL EOF，界面显示错误与重试；
  网络恢复后可继续。pytest 与前端构建全绿。

## 2026-12-05 书架唯一入口

- 移除左侧课程树；默认入口为全宽书架，已有讲次直接阅读。
- 讲次页增加“← 书架”，不再依赖侧栏导航。
- 新建构建仍从书架右上角进入引导向导。

## 2026-12-05 后端驱动引导构建 + 暂停

- 新增 `POST /api/spoc/build`：后端一个任务完成下载 + asr/slides/board/
  timeline/material/render；前端只轮询任务状态，不再自己串阶段。
- `import_lecture` 跳过 manifest 中已完成且文件存在的流；恢复时从断点继续。
- `pipeline` 只运行未完成阶段；暂停时当前阶段结束后停止（下载会立即停并保留
  `.part`），任务状态 `paused`，再次 build 可继续。
- 新增 `POST /api/tasks/{id}/pause`；GuidedBuild 只显示当前阶段、进度和
  暂停/继续按钮。
- 实测受 SPOC 接口 502 阻塞，真实下载全流程未能完成；界面已能显示错误。
  pytest 全绿，前端构建通过。

## 2026-12-05 后端构建与暂停（补充）

- `/api/spoc/build` 单任务执行下载 + 全部处理阶段；`/api/tasks/{id}/pause`
  请求暂停。前端 GuidedBuild 只轮询任务、显示阶段/进度和暂停/继续。
- 暂停中下载会立即停并保留 `.part`；ASR/板书等阶段需等当前阶段结束。
  继续时同一 build 接口会跳过已完成流和已完成阶段。
- 实测本机网络：www/classroom/sso 可达，spoc.buaa.edu.cn 的 TLS 握手
  失败（fake-IP 198.18.1.32；DoH 真实 IP 106.39.44.37 仍失败），
  浏览器也超时。因此真实 SPOC 下载全流程当前无法完成；需切换 VPN
  节点/校园网络规则后再跑。

## 2026-12-06 板书性能修复

- 根因一：旧 `board.run` 对每个状态单独启动 ffmpeg 从 2.4GB 教师流 seek
  抽全帧；154794 有数百个状态，进程启动/seek 成本巨大。
- 根因二：`visual.group_frames` 每次比较都重新打开图片，长视频分组慢。
- 修复：
  - 一次性抽 1440px 采样帧，分组后直接从 `frames[state.representative]`
    裁剪，不再逐状态 ffmpeg。
  - `_gray_and_hash` 每帧只打开一次，同时得到分组灰度与 dHash。
  - CLI board、分组、裁剪都输出进度（每 5%）。
- 5 分钟片段基准：抽帧 6.6s；分组 10.0s → 2.9s；裁剪 50 张 1.0s。
- 154794 全量跑通：8904 帧，输出 284 张 645x368 板书；`.work` 正常清理。
  pytest 全绿。

## 2026-12-07 ASR 术语后处理消融（修正版）

- 旧实验只统计“被接受的替换是否正确”，没有对“不该替换”的候选评分；
  不同变体接受数不同，precision 不可比，无法判断是否过度纠正。
- 新实验固定候选池：38 个自然候选 + 35 个对抗负例，所有变体在同一池子上
  回放；三评审盲评 correct/wrong/uncertain，多数票；每个候选都计入
  TP/FP/FN/TN，输出 precision/recall/F1/accuracy/FPR/FNR + bootstrap 95%CI。
- 对抗负例构造：保留真实出现的 before，把 after 换成与 before 最相似、
  但语义不同的术语，置信度固定 0.92，专门压测相似度/置信度门槛。
- 结果（73 个候选；自然 37 对/1 错，对抗 35 全错）：
  - char≥0.5：P .73 / R .59 / F1 .66
  - pinyin≥0.9：P .88 / R .38 / F1 .53
  - or：P .75 / R .65 / F1 .70；自然候选 P=1.0，8 个 FP 全来自对抗负例
  - or+conf75：P .72 / R .57 / F1 .64；置信度门槛没有降低对抗 FP
  - or+evidence300：P 1.0 / R .11 / F1 .20；证据时间窗过严
  - or+独立上下文复核：P 1.00 / R .62 / F1 .77；复核丢弃 9 个接受项
    （8 个对抗负例 + 1 个自然正确）
- 结论：第一道门用 `char≥0.5 OR pinyin≥0.9` 提候选；第二道门用独立 LLM
  在上下文里复核，只保留 keep。不要把置信度/证据时间当硬门槛。
  复核在后台完成，不增加用户回退负担。
- 限制：单讲次、LLM 金标非人工金标、候选生成召回未评估；需第二讲次和
  人工抽查后再进生产。

## 2026-12-07 术语校正投入生产

- 新增 `termfix` 阶段，顺序为 asr → slides → board → termfix → timeline →
  material → render；在 board 之后运行以使用板书截图提取术语。
- 新模块：
  - `transcript.py`：优先读取 `transcript/transcript.corrected.json`，但
    只有 `source_sha256` 与原始转录一致时才生效；否则回退原文。
  - `termfix.py`：板书术语提取 → LLM 候选 → 规则门
    `char≥0.5 OR pinyin≥0.9` → 独立上下文复核 → 非重叠应用。
    每段最多 2 处、总计最多 60 处；OpenCC t2s 转简体。
- 原始 `transcript.json` 不修改；校正失败标记 `termfix=skipped`，记录原因，
  不阻塞后续阶段，下游自动回退原文。
- `pipeline.RunOptions.termfix/termfix_model`；CLI `--no-termfix`、
  `--termfix-model`；WebAPI run/build 增加 `termfix`；前端增加“术语校正”节点。
- 依赖声明：`opencc-python-reimplemented>=0.1.7`、`pypinyin>=0.55`。
- 真实讲次 154794/6025938 实测：
  - 首次直接 run：41 候选 → 规则 24 → 复核 23 → 应用 22，8.7s。
  - 正式 `pipeline.run(stages=["termfix"])`：19 候选 → 应用 12，6.1s；
    写入 manifest complete。
  - WebAPI `POST /api/lectures/154794/6025938/run`：44 候选 → 应用 16，
    task complete，stage complete。
  - 时间轴读取校正转录后，“去心邻域” 4 次；timeline inputs 指向 corrected
    的哈希；缓存命中的二次调用 0.022s，不再访问 LLM。
- 测试：新增 `tests/test_termfix.py` 8 项；全量 `pytest` 通过；
  前端 `npm run build` 通过。

## 2026-12-07 多模态转录修复取代术语替换

- 用户确认 v3 多模态修复可接受，要求投入生产并删除旧词语替换方法。
- 删除 `src/buaa_rec/termfix.py` 与 `tests/test_termfix.py`；
  新增 `src/buaa_rec/repair.py` 和 `tests/test_repair.py`。
- 新阶段 `repair`，顺序：asr → slides → board → repair → timeline →
  material → render；输出 `transcript/transcript.repaired.json`。
- 流程：按时间配对最近可用投影帧（跳过 <60KB 空白帧）→ 并发提取投影文字
  （缓存 `transcript/board_text.json`）→ 按帧分组并发修复（默认 8 workers，
  每批 ≤6 段）→ 写派生转录并保留 `source=board/inferred/asr`、`uncertain`。
- 原始 `transcript.json` 不修改；修复失败标记 `repair=skipped`，部分批次失败
  标记 `partial`，下游回退原文。`transcript.py` 只识别 `transcript.repaired.json`。
- API/CLI：`RunOptions.repair/repair_model/repair_workers/repair_apply_uncertain`；
  CLI `--no-repair`、`--repair-model`、`--repair-workers`；WebAPI run/build
  增加 `repair` 字段；前端节点改为“转录修复”。
- 真实讲次 154794/6025938 冷启动实测：304 段、95 帧、113 批，
  改动 225 段（投影来源 96、推理来源 78、不确定 177），161.2s，
  `failed_batches=0`，`board_failed=1`；缓存命中二次运行 0.067s。
  时间轴读取 repaired 后“去心邻域” 12 次、“洛朗级数” 21 次。
- 依赖：保留 `opencc-python-reimplemented`，移除 `pypinyin`。
- 全量 `pytest` 与前端 `npm run build` 通过。

## 2026-12-14 Studio 产物一键导出

- 资源预览界面在 `PPT`、`板书` 分组标题旁增加“一键导出”。
- 新接口：`GET /api/lectures/{course}/{lecture}/export/{slides|board}`，
  将分组目录打包为 ZIP（包含 `slides.json`/`board.json` 与图片，排除 `.work`）。
- 前端通过 `api.exportGroup` 跳转下载；导出文件名为
  `{course}_{lecture}_{slides|board}.zip`。
- 实测 154794/6025938 板书导出：365 项，33.7 MB ZIP，含 `board/board.json`。
- 后端全量 `pytest` 通过，前端 `npm run build` 通过。

## 2026-12-14 PPT 去重消融与合并

- 人工真值：
  - `155014/6067942` 180–450s：4 个状态（二维码登录页 → 幻灯片编辑态 → 全屏幻灯片 → 代码编辑器），忽略二维码动画、通知、鼠标和选区。
  - `155014/6067942` 600–900s：1 个静态幻灯片状态。
- 消融（边界 F1，过渡窗口 / 静态窗口）：
  - baseline：0.38 / 1.00，17 / 1 个状态
  - crop 2%–96%：0.36 / 1.00
  - stable_diff 0.005/0.010：0.38 / 1.00
  - hamming 0/8：0.31–0.38 / 1.00
  - min_diff 0.02：0.73 / 1.00
  - **代表帧后合并 0.15：1.00 / 1.00，4 / 1 个状态**
  - 后合并 0.20 同为 1.00，但阈值更激进，不采用。
- 结论：只采纳“相邻状态代表帧差异 <0.15 则合并”；
  裁边、stable_diff、dHash 阈值和全局提高 min_diff 均不采纳。
- 新增 `visual.merge_similar_states`；`slides.run` 默认 `merge_diff=0.15`。
- 实测 `155014/6067942` 全量：220 → 78 张（single 76 / animation 2），耗时 122.8s。
- 测试：新增 `test_visual.py` 合并测试；全量 `pytest` 通过。

## 2026-12-16 Studio 全课程目录与在线截帧

- 目录表接入 `data/catalog/autumn2026_courses.csv`（4,877 门）和
  `autumn2026_lectures.csv`（58,919 讲，47,743 条有在线 URL）。
- 新增 `catalog.py` 与 API：
  - `GET /api/catalog/courses?q=...`：按课程名/教师/课程号搜索；
  - `GET /api/catalog/courses/{course_id}`：课程讲次列表；
  - `POST /api/catalog/courses/{course_id}/refresh`：从 SPOC 课堂重新拉取讲次，
    合并到 `data/catalog/refresh_overlay.json`，不改写原 CSV；
  - `GET /api/catalog/frame?course_id=&sub_id=&t=&kind=ppt|teacher`：
    ffmpeg 在线 seek 截帧，带缓存，不下载完整视频。
- 新增 `POST /api/catalog/capture-ppt`：从在线 PPT 流抽采样帧、去重后写入
  `slides/`，不落盘原视频；用于替代“为了 PPT 下载全视频”。
- 新增 `slides.capture_online`；复用去重合并算法 `merge_diff=0.15`。
- WebUI 新增“全部课程”：搜索课程、选择讲次、在线播放、跳转时间点、
  截取 PPT/教师画面、在线生成去重 PPT、下载并处理。
- 测过：`154930 俄语二外(1)` 搜索/讲次/播放；`161450/6000262` 在线截取 PPT；
  `160730/6049238` 在线生成 PPT 不产生 raw 视频；refresh 返回 16 讲
  `added=0 updated=16`。
- 产出导出：
  - `GET /api/lectures/{course}/{lecture}/export/pack`：zip 包含 meta、manifest、
    slides、board、transcript、material、report.md，不含 raw；
  - `GET /api/lectures/{course}/{lecture}/export/report`：Markdown 报告。
  - 顶部新增“导出 Pack”“导出报告”按钮。
- 全量 `pytest` 通过；前端 `npm run build` 通过。

## 2026-12-17 书架聚合、教案链修复、批量处理

- 书架按课程聚合：每个课程一张卡，显示讲次数/已完成数，展开后显示讲次。
- 修复章节化教案幻灯片引用路径：`../slide/sXXXX.png` → `../slides/sXXXX.png`；
  已有《与柏拉图对话》`159386/6077042` 教案已迁移并重新渲染，33 个引用
  在浏览器中可正常打开（overlay 图片 1920px）。
- 批量处理：
  - `POST /api/catalog/batch`，`mode=ppt` 只在线生成去重 PPT；
    `mode=full` 逐讲下载并跑完整流程。
  - 任务状态返回逐讲结果；单讲失败不阻塞，整批为 `partial`。
  - WebUI 讲次列表增加复选框、全选有回放、“批量生成 PPT”“批量下载并处理”，
    并显示进度与失败讲次。
- 自动刷新回放：打开课程自动 refresh；overlay 绑定表签名，下学期换表自动失效；
  `refresh_overlay.json` 持久化。
- 测试：`test_chapters.py` 新增引用路径回归测试；全量 `pytest` 通过，
  前端构建通过；浏览器验证书架 8 门课程聚合和展开讲次。

## 2026-12-17 UI 收口与存储位置

- 书架课程聚合卡不再提供“打开教案”（多讲不明确）；讲次卡提供
  “打开教案”（只新开 material/index.html）和“进入课程”（进入产物界面）。
- 章节化教案恢复视频时间戳链接：每章 `[▶ hh:mm:ss](../raw/teacher.mp4#t=秒)`；
  已批量迁移 154794/155014/159386/160310 等 5 个包并重渲染。
- 批量框选黑板改为“统一区域”模板：框选一帧后套用到全部讲次，逐讲可微调；
  模板按 course_id 存 localStorage。
- 存储位置配置：
  - `~/.buaa-rec.json` 保存 `storage_root`；CLI `_web_root` 优先级
    `--root` > `BUAA_REC_ROOT` > 用户设置 > `./data`；
  - `GET/POST /api/storage`；教案设置里可输入并保存，重启后生效。
- 全量 `pytest` 通过；前端构建通过；浏览器验证柏拉图教案视频按钮可播放本地
  teacher.mp4、课程卡无打开教案按钮、讲次卡两个按钮正常。
