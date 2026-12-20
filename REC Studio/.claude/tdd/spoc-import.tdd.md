# TDD Evidence — SPOC 导入（HAR 驱动）

- 日期：2026-12-04
- 输入：`抓包/classroom.msa.buaa.edu.cn.har`（已 gitignore，不入库）
- 运行器：`python -m pytest -q`（pytest 8.3.4）
- 范围：`spoc_msa.py`、CLI `spoc list/import`、WebAPI `/api/spoc/*`、前端 SPOC tab

---

## 1. 用户旅程

1. 作为学生，我导入已有会话（Cookie + username/tenant-id），不用密码。
2. 作为学生，我输入课程 ID，看到该课程的讲次列表。
3. 作为学生，我选择一节讲次，工具自动解析教师流与 PPT 流并下载到本地。
4. 作为学生，导入完成后能在课程 → 讲次树里看到它，并显示双流 `complete`。

---

## 2. RED / GREEN 记录

### 2.1 解析与客户端

- **RED**：`python -m pytest tests/test_spoc_msa.py -q`
  ```
  E   ModuleNotFoundError: No module named 'buaa_rec.spoc_msa'
  ```
- **GREEN**：实现 `spoc_msa.py` 后
  ```
  5 passed
  ```

### 2.2 会话持久化与导入

- **RED**：新增 `test_spoc_session_store_roundtrip`、`test_import_lecture_downloads_both_streams`
  ```
  E   ImportError: cannot import name 'import_lecture' from 'buaa_rec.spoc_msa'
  ```
- **GREEN**：
  ```
  7 passed
  ```

### 2.3 WebAPI

- **RED**：`python -m pytest tests/test_spoc_webapi.py -q`
  `/api/spoc/session` 返回 SPA HTML，`json.decoder.JSONDecodeError`。
- **GREEN**：实现 `/api/spoc/session`、`/lectures`、`/import` 后
  ```
  8 passed
  ```

### 2.4 CLI

- **RED**：`python -m pytest "tests/test_cli.py::test_cli_spoc_list_and_import" -q`
  ```
  SystemExit: 2
  buaa-rec: error: argument command: invalid choice: 'spoc'
  ```
- **GREEN**：
  ```
  1 passed
  ```

### 2.5 cURL 会话导入

- **RED**：`ImportError: cannot import name 'parse_curl_headers'`；
  `PUT /api/spoc/session {"curl": ...}` 返回 400。
- **GREEN**：实现 `parse_curl_headers` 与 WebAPI cURL 分支后
  ```
  10 passed
  ```

### 2.6 全量

- `python -m pytest -q` → `52 passed`
- `npm --prefix web run build` → `tsc --noEmit` + `vite build` 成功

### 2.7 浏览器（生产模式）

本地 mock SPOC 服务（契约与 HAR 一致）+ `buaa-rec web`：

1. 打开空数据目录，点击「新建讲次」→ 默认 tab 是「从 SPOC 导入」。
2. 填 Cookie / username / tenant-id，保存 → "会话已配置"。
3. 输入课程 ID → 列出 2 个讲次。
4. 点击导入 → 任务完成。
5. 侧栏出现 `154794` → `第一讲 绪论`；概览显示
   `teacher complete 19.5 KB`、`ppt complete 19.5 KB`，来源 `spoc`。

### 2.8 CAS 账号密码登录

- **RED**：`ModuleNotFoundError: No module named 'buaa_rec.sso'`
- **GREEN**：实现 `sso.py` 后 `3 passed`
- **WebAPI RED**：`POST /api/spoc/login` → `405`
- **WebAPI GREEN**：实现端点后 `1 passed`

### 2.9 浏览器账号密码登录

mock CAS + mock SPOC + `buaa-rec web`：

1. SPOC tab →「方式一：账号密码登录」
2. 输入 `student/secret` →「登录」
3. 显示"登录成功，会话已保存"/"会话已配置"
4. 输入课程 ID → 列出讲次 → 导入
5. 首次导入失败：`[WinError 5] 拒绝访问`（前端读 `meta.json` 与后台写入冲突）
6. 在 `core/atomic.py` 对 `os.replace` 的 `PermissionError` 增加重试后，
   重试导入成功，teacher/ppt 均 `complete`

---

## 3. 测试规格

| # | 保证 | 测试 | 类型 | 结果 |
| --- | --- | --- | --- | --- |
| 1 | 目录 `content` 为 JSON 字符串时可解析出教师流与时长 | `test_parse_catalogue_handles_json_content` | unit | PASS |
| 2 | 缺少 `result.data` 时返回空列表而不抛异常 | `test_parse_catalogue_tolerates_missing_payload` | unit | PASS |
| 3 | 单讲信息优先取 teacher/ppt 两个 preview_url | `test_parse_sub_info_prefers_teacher_and_ppt` | unit | PASS |
| 4 | 媒体请求带 Referer 与 Origin | `test_media_headers_include_referer_and_origin` | unit | PASS |
| 5 | 客户端发送 username/tenant-id/referer，并解析目录与单讲 | `test_client_lists_lectures_and_resolves_streams` | integration (mock) | PASS |
| 6 | 会话可保存并读回 | `test_spoc_session_store_roundtrip` | unit | PASS |
| 7 | 导入下载教师流与 PPT 流并标记 complete | `test_import_lecture_downloads_both_streams` | integration (mock) | PASS |
| 8 | WebAPI 会话/列表/导入完整闭环 | `test_spoc_session_list_and_import` | integration (uvicorn) | PASS |
| 9 | CLI `spoc list` / `spoc import` 可用 | `test_cli_spoc_list_and_import` | integration | PASS |
| 10 | 从 bash/cmd 两种 cURL 格式提取请求头 | `test_parse_curl_headers_handles_bash_and_cmd` | unit | PASS |
| 11 | WebAPI 接受 cURL 并保存会话 | `test_spoc_session_from_curl` | integration (uvicorn) | PASS |
| 12 | CAS 表单登录并保存 Cookie/headers | `test_sso_login_returns_session` | unit (mock CAS) | PASS |
| 13 | 密码错误抛 `SsoAuthError` | `test_sso_wrong_password_raises` | unit | PASS |
| 14 | 出现验证码时抛 `SsoCaptchaRequired` | `test_sso_captcha_raises` | unit | PASS |
| 15 | WebAPI 账号密码登录并保存会话 | `test_spoc_password_login` | integration (uvicorn) | PASS |
| 16 | 原子写在目标被占用时重试 | `test_atomic_write_retries_permission_error` | unit | PASS |

---

## 4. 过程中发现的回归

GateGuard 曾中断部分编辑，导致两个导入没有被应用：

1. `webapi.py` 缺少 `from . import __version__`，`/api/health` 500。
2. `cli.py` 缺少 `import socket`，`_ensure_port_free` NameError。

两者都被全量测试捕获并修复。教训：批量编辑被拦截后必须重新核对，不能假设整批已应用。

---

## 5. 覆盖与已知缺口

- 未配置 `pytest-cov`，本轮不声称覆盖率数字。
- 未使用真实 SSO；真实登录可能有验证码/二次验证，当前只做检测与停止。
- 真实登录后的 Cookie/token 形态是否足够调用业务接口未验证。
- 媒体 URL 是否需要 `clientUUID` / `t` 未确认。
- 前端只有构建验证 + 浏览器手测，没有 Playwright 自动化。

---

## 6. 证据保留

RED/GREEN 输出均来自本次运行的终端输出；浏览器步骤通过 Chrome DevTools 快照确认。
