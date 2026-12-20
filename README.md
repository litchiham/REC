# REC

BUAA 课程回放与课件处理工具集合，包含三个并列项目：

| 目录 | 作用 |
|---|---|
| `REC Studio/` | 完整流水线：下载、ASR、PPT/板书提取、多模态修复、章节教案、资料包导出 |
| `REC Studio Lite/` | 轻量独立版：浏览全部课程、批量提取 PPT、批量导出 PPT |
| `REC Library/` | 在线回放流式定位原型与课程目录扫描脚本 |

## REC Studio

完整流水线本地工具，后端 Python，前端 React + Vite + TypeScript。

```powershell
cd 'REC Studio'
$env:PYTHONPATH = "src"
python -m buaa_rec web --port 8790
```

前端开发模式：

```powershell
cd 'REC Studio\web'
npm install
npm run dev
```

测试：

```powershell
cd 'REC Studio'
python -m pytest -q
```

## REC Studio Lite

独立单文件服务，只保留三项功能：浏览全部课程、批量提取 PPT、批量导出 PPT。

```powershell
cd 'REC Studio Lite'
python rec_lite.py --port 8792
```

打开 `http://127.0.0.1:8792/`。

- 默认复用 `REC Studio/data/spoc_session.json` 中的 SPOC 会话，也可用 `--session` 指定；
- PPT 提取采用远程 seek：25 秒粗扫 → 切换点二分细化 → 最终状态 1920×1080 截取，不下载完整 PPT 视频；
- 依赖：Python 3.10+、`requests`、`Pillow`、`numpy`、`ffmpeg`。

测试：

```powershell
cd 'REC Studio Lite'
python -m pytest -q tests/test_rec_lite.py
```

## REC Library

在线回放流式定位原型。文档见 `REC Library/md/`，原型代码见 `REC Library/prototype/`。

```powershell
cd 'REC Library\prototype'
python server.py --port 8766
```

浏览器打开 `http://127.0.0.1:8766/`。

## 不提交的内容

仓库不包含以下内容，需在本机生成：

- SPOC/CAS 会话、Cookie、Token、密码、`tmp-test-keys.md`、`.env`；
- `REC Studio/data/`、`REC Studio/抓包/`、Lite 的提取结果 `data/courses/`；
- 前端 `node_modules/`、`dist/`；
- 大型临时扫描 JSONL 与测试截图。

使用前请通过 REC Studio 登录获取本地会话；不要把任何凭据提交到仓库。
