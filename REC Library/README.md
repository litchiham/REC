# REC Library

REC Studio 的客户端项目。当前先做“在线视频流式播放”验证，避免 Library 用户先下载完整录像。

## 已验证的结论

本地课程包 `manifest.json` 的 `streams[].resolved_url` 是公开在线 MP4：

```text
https://resource.msa.buaa.edu.cn/play/2/.../....mp4
```

实测：

- 支持 HTTP Range：`Range: bytes=0-1023` 返回 `206 Partial Content`；
- 浏览器直接打开 `...mp4#t=3600`，从约 3604 秒开始播放；
- 浏览器内 `<video>` + `currentTime = 3600` 同样生效；
- 播放 `t=8000` 时 `currentTime ≈ 8005`，`duration ≈ 8904`；
- Network 面板中媒体请求为 **206**，没有下载完整 2.2GB 文件；
- 在线源返回 `Access-Control-Allow-Origin`，页面内嵌播放不需要代理。

## 原型

```text
prototype/
  spoc_stream.py   本地包 → 在线 URL → 时间点 URL
  server.py        本地静态页 + /api/stream 查询
  player.html      浏览器播放器，支持 ?course=&lecture=&t=
  test_spoc_stream.py
  stream-test.png  浏览器实测截图
```

运行：

```powershell
cd 'D:\Project\Buaa_Class_REC\REC Library\prototype'
python server.py --port 8766
```

浏览器打开：

```text
http://127.0.0.1:8766/?course=154794&lecture=6025938&t=3600
```

只解析地址、不启动服务：

```powershell
python spoc_stream.py --course 154794 --lecture 6025938 --time 3600 --json
```

测试：

```powershell
python -m unittest -v test_spoc_stream
```

## 关键限制

- 当前依赖本地包里的 `resolved_url`；不是从 SPOC 页面实时解析。
- 在线地址当前可公开访问；如果后续需要登录 Cookie，Library 应增加本地代理/会话注入，而不是把 Cookie 暴露给前端。
- `#t=` 只在**新导航**时可靠；页面内跳转应在 `loadedmetadata` 后设置 `video.currentTime`，原型已这样做。
- 该地址是课堂录像 MP4，不是 `spoc.buaa.edu.cn` 的课程详情页；若产品要求“打开 SPOC 页面并定位”，还需接入 SPOC 播放页/接口。
