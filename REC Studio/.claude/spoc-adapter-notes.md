# SPOC 适配器 — 抓包契约与实现

最后更新：2026-12-04
来源：用户提供的 `classroom.msa.buaa.edu.cn.har`（仅提取结构，值不入库）

> 本文只记录**端点、字段名与结构**。
> 不包含 Cookie、token、签名、真实 ID 或媒体哈希。

---

## 1. 平台

| Host | 用途 |
| --- | --- |
| `classroom.msa.buaa.edu.cn` | 主站、单讲信息、用户、学习权限 |
| `yjapi.msa.buaa.edu.cn` | 课程目录（catalogue） |
| `resource.msa.buaa.edu.cn` | 媒体与缩略图 |
| `socketioapp / goim` | 实时消息（本项目不用） |

---

## 2. 课程目录

```
GET https://yjapi.msa.buaa.edu.cn/courseapi/v2/course/catalogue?course_id=<id>
```

响应：

```
{
  "success": true,
  "result": {
    "data": [
      {
        "sub_id": "...",
        "title": "...",
        "start_at": "...",
        "pic": "https://resource.../thumb/....jpg",
        "content": "<JSON string>"
      }
    ]
  }
}
```

`content` 是 **JSON 字符串**，解析后：

```
content.save_playback.contents          -> 教师流 mp4 URL
content.save_playback.contents_duration -> 秒
content.playback.url                    -> 教师流 mp4 URL（备用）
```

抓包中 14 个条目全部可解析。

---

## 3. 单讲信息（含 PPT 流）

```
GET https://classroom.msa.buaa.edu.cn
      /courseapi/v3/portal-home-setting/get-sub-info?course_id=<id>&sub_id=<id>
```

响应 `data` 中有多组等价字段，实现按以下顺序取：

1. `segment_video_list[0].teacher_list.preview_url` / `.ppt_list.preview_url`
2. `video_list[]`：按 URL 中 `/teache` 或 `/ppt` 区分
3. `playurl[0]`（教师流）
4. `content.save_playback.contents`

---

## 4. 媒体

- 直链 mp4：`https://resource.msa.buaa.edu.cn/play/2/firm_files/.../*.mp4`
- 支持 `Range`，抓包为 `206 Partial Content`
- 抓包中的媒体请求**没有 Cookie / Authorization**，带 `Referer` 与 `Origin`
- 播放器会附加 query：`clientUUID`、`t`（用途未确认）

实现：原样使用目录/单讲返回的 URL，发送
`Referer: https://classroom.msa.buaa.edu.cn/livingroom` 与
`Origin: https://classroom.msa.buaa.edu.cn`。

**未确认**：媒体是否强制要求 `clientUUID` / `t`。若真实下载返回 403，
下一步应先补这两个参数，而不是猜测其他接口。

---

## 5. 会话

- 抓包中 `study-auth` 请求带 `username` 与 `tenant-id` 请求头。
- 目录请求未显示 Cookie/Authorization（很可能被导出工具过滤）。
- 因此会话导入同时接受：
  - Cookie 字符串 / Netscape 文件
  - 任意请求头 JSON（`username`、`tenant-id`、`Authorization` 等）
- 保存位置：`<root>/spoc_session.json`，权限 `0600`，不入库。

---

## 6. 端点覆盖（测试用）

`<root>/spoc.config.json` 可覆盖默认地址：

```json
{
  "catalogue": "https://yjapi.msa.buaa.edu.cn/courseapi/v2/course/catalogue",
  "sub_info": "https://classroom.msa.buaa.edu.cn/courseapi/v3/portal-home-setting/get-sub-info",
  "origin": "https://classroom.msa.buaa.edu.cn"
}
```

生产环境不需要该文件；测试用本地 mock 覆盖。

---

## 7. 实现位置

| 文件 | 作用 |
| --- | --- |
| `src/buaa_rec/spoc_msa.py` | 目录/单讲解析、客户端、会话持久化、讲次导入 |
| `src/buaa_rec/cli.py` | `spoc list` / `spoc import` |
| `src/buaa_rec/webapi.py` | `/api/spoc/session`、`/lectures`、`/import` |
| `web/src/App.tsx` | "从 SPOC 导入" 默认 tab |

---

## 8. 登录（CAS）

入口（来自前端 `config.js` 的 `LOGIN_URL/CASAPI`）：

```
GET https://yjapi.msa.buaa.edu.cn/casapi/index.php
    ?r=auth/login&auType=cmc&tenant_code=21
    &forward=<urlencode(classroom 地址)>
```

302 到：

```
https://sso.buaa.edu.cn/login?service=<urlencode(casapi 回调)>
```

登录表单：

```
POST https://sso.buaa.edu.cn/login?service=...
username=<学号>
password=<密码>
type=username_password
execution=<页面隐藏值>
_eventId=submit
submit=LOGIN
```

- 首次打开登录页**没有验证码输入框**；页面内有 captcha 相关 JS，
  可能在失败/风控时启用。实现检测到 captcha 字段或"验证码"文本即抛
  `SsoCaptchaRequired`，**不绕过**。
- 登录成功后保存 CAS/业务 Cookie；`username` 头取输入的学号，
  `tenant-id` 取配置（当前为 `21`）。
- 若最终 URL 带 `token` / `access_token`，会附加 `Authorization: Bearer <token>`。
- 密码只在内存中用于一次 POST，不落盘、不写日志。

---

## 9. 已验证 / 未验证

已验证（mock 契约 + 浏览器）：

- 读目录 → 列出讲次
- 读单讲 → 教师流 + PPT 流
- 导入双流并按 Range 下载
- 会话保存与复用

未验证（需要真实会话）：

- 真实 Cookie/Headers 是否足够
- 媒体是否需要 `clientUUID` / `t`
- 真实课程的分辨率、时长与下载速度

---

## 10. 智学北航（spoc.buaa.edu.cn）

### 10.1 登录与 Token

```
GET https://spoc.buaa.edu.cn/spocnewht/cas
 -> 302 https://sso.buaa.edu.cn/login?service=.../spocnewht/casLogin
 -> 302 https://spoc.buaa.edu.cn/spocnew/cas?token=<JWT>&refreshToken=<uuid>
```

- 业务请求头：`Token: Inco-<JWT>`、`RoleCode: 01`（学生）。
- Token 不是 Cookie；classroom 的 `username`/`tenant-id` 不能用于 SPOC。
- 过期后：`POST /spocnewht/sys/refreshToken`，body `{"refreshToken":"..."}`，
  返回 `content.token` 与 `content.refreshToken`。
- 密码只用于 CAS POST，不落盘；`spoc_session.json` 保存 cookies、headers、
  `refresh_token`（权限 `0600`）。

### 10.2 学期列表

```
POST https://spoc.buaa.edu.cn/spocnewht/component/queryXnxq
```

无请求体；响应 `content[]`：`xnxq`、`xnxqmc`、`sfdqxq`（`1` = 当前学期）。
2026 秋季为 `2026-20271` / `2026秋季`。

### 10.3 学期选课列表

```
POST https://spoc.buaa.edu.cn/spocnewht/inco/ht/queryListByPage
{"param":"<AES-CBC Base64>"}
```

解密后的明文：

```json
{"sqlid":"id178694544354445a8cfabbe8d7a5dd594c9669eefbd",
 "xnxq":"2026-20271","kcmc":"","pageNum":1,"pageSize":100}
```

AES 参数来自前端 bundle：AES-128-CBC + ZeroPadding，
key `inco12345678ocni`、iv `ocni12345678inco`；仅为协议常量，不是用户凭据。
响应 `content.list[]`：`kcid`、`kcmc`、`jw_kcdm`、`skjs`、`xnxq`、`rwh`。

### 10.4 课程直录播 → 课堂 course_id

```
GET /spocnewht/lbsp/queryRwhList?kcid=<kcid>
 -> content[].RWH
GET /spocnewht/yun/getHxyTimestampAndSignature2
    ?kcid=<kcid>&rwh=<RWH>&type=&isxs=0
 -> content.ktsl_url / bind_id / username / realname / timestamp / signature
GET <ktsl_url>?bind_id=...&username=...&signature=...
 -> 302 https://classroom.msa.buaa.edu.cn/coursedetail?course_id=<数字>
```

**关键教训**：不能用 classroom `account-profile/study` 的课程列表判断有无录像，
也不能按课程代码猜 `course_id`。同一门课可能有多个教学班，例如
2026 秋季复变函数：`study` 里是 154794（周四班），当前 SPOC 班级
`kcid` 解析出 155782（周五班）。理论力学不在 `study` 列表，但解析出
152246，有 32 讲。因此必须在用户点击课程时按 `kcid` 解析。

### 10.5 实测（2026-12-04）

- `queryXnxq`：19 个学期，当前 2026秋季。
- 2026 秋季：19 门课（与 SPOC 页面截图一致）。
- 理论力学A（1）→ 152246 → 32 讲。
- 复变函数与积分变换 → 155782 → 14 讲（周五 8,9,10 节）。
- Token 约 30 分钟过期；刷新接口已验证并接入。
