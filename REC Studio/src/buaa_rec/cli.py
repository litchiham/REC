"""命令行入口。"""

from __future__ import annotations

import argparse
import json
import logging
import os
import socket
import sys
from pathlib import Path

import requests

from . import __version__, asr, board, chapters, pipeline, render, slides, timeline
from .acq.downloader import Downloader, sha256_file
from .acq.resolver import SourceRef, StaticResolver
from .acq.session import load_session
from .acq.spoc import SpocClient, SpocConfig
from .core.errors import BuaaRecError, ConfigError, NotConfigured
from .llm import LlmClient, LlmConfig
from .spoc_msa import (
    SpocMsaClient,
    extract_course_id,
    import_lecture as import_spoc_lecture,
    load_endpoints,
    load_spoc_session,
)
from .core.layout import ROLE_FILENAMES, LecturePackage, package_from_path
from .core.manifest import load_manifest, load_meta, redact_url, save_manifest, save_meta
from .core.models import CourseInfo, LectureInfo, Manifest, Meta, StreamEntry, now_iso

MEDIA_SUFFIXES = (
    ".mp4",
    ".m4v",
    ".mov",
    ".mkv",
    ".webm",
    ".m4a",
    ".mp3",
    ".wav",
    ".flac",
)
HLS_SUFFIXES = (".m3u8",)


def _root(args: argparse.Namespace) -> Path:
    root = args.root or os.environ.get("BUAA_REC_ROOT")
    if not root:
        raise ConfigError("未指定数据目录：使用 --root 或设置 BUAA_REC_ROOT")
    return Path(root).expanduser()


def _user_settings_path() -> Path:
    return Path.home() / ".buaa-rec.json"


def _web_root(args: argparse.Namespace) -> Path:
    """Web 入口：--root > BUAA_REC_ROOT > 用户设置 > ./data。"""
    root = args.root or os.environ.get("BUAA_REC_ROOT")
    if root:
        return Path(root).expanduser()
    settings = _user_settings_path()
    if settings.exists():
        try:
            data = json.loads(settings.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            data = {}
        if isinstance(data, dict) and data.get("storage_root"):
            return Path(str(data["storage_root"])).expanduser()
    return Path.cwd() / "data"


def _ensure_port_free(port: int) -> None:
    """在启动前检查端口，避免用户连到旧的 buaa-rec 进程。"""
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe.bind(("127.0.0.1", port))
    except OSError as exc:
        raise ConfigError(
            f"端口 {port} 已被占用（很可能是一个旧的 buaa-rec web 进程）。"
            "请换一个 --port，或先结束占用该端口的进程。"
        ) from exc
    finally:
        probe.close()


def cmd_init(args: argparse.Namespace) -> int:
    root = _root(args)
    root.mkdir(parents=True, exist_ok=True)
    print(f"数据目录：{root}")
    return 0


def cmd_new(args: argparse.Namespace) -> int:
    root = _root(args)
    package = LecturePackage.create(root, args.course, args.lecture).ensure()
    meta = Meta(
        course=CourseInfo(id=args.course, title=args.course_title or ""),
        lecture=LectureInfo(
            id=args.lecture,
            title=args.title or "",
            source=args.source,
        ),
        language=args.language,
    )
    save_meta(package, meta)

    manifest = Manifest(lecture_id=args.lecture)
    for role, url in (("teacher", args.teacher), ("ppt", args.ppt), ("audio", args.audio)):
        if url:
            manifest.upsert(
                StreamEntry(
                    role=role,
                    path=f"raw/{ROLE_FILENAMES[role]}",
                    page_url=url,
                )
            )
    save_manifest(package, manifest)
    print(f"已创建：{package.root}")
    return 0


def _make_resolver(
    http: requests.Session,
    session,
    meta: Meta,
    entry: StreamEntry,
    spoc_client: SpocClient | None,
):
    url = entry.page_url or ""
    if not url:
        raise ConfigError(f"{entry.role} 没有来源地址")
    clean = url.split("?", 1)[0].split("#", 1)[0].lower()
    if clean.endswith(HLS_SUFFIXES):
        raise NotConfigured("暂不支持 HLS（.m3u8）；当前版本只处理直链文件")
    if clean.endswith(MEDIA_SUFFIXES):
        session.apply(http, url)
        return StaticResolver(SourceRef(url=url, label=entry.role))
    if spoc_client is None:
        raise NotConfigured("该来源不是直链媒体；请用 --spoc-config 指定端点，或改用直链 URL")
    session.apply(http, spoc_client.config.base_url)
    return spoc_client.resolver_for(meta.lecture.id, entry.role)


def cmd_fetch(args: argparse.Namespace) -> int:
    package = package_from_path(Path(args.package))
    manifest = load_manifest(package)
    meta = load_meta(package)
    session = load_session(
        cookie_file=args.cookie_file,
        cookie_string=args.cookie,
        header_file=args.header_file,
    )
    http = requests.Session()
    downloader = Downloader(
        http,
        max_attempts=args.retries,
        backoff=args.backoff,
        timeout=(args.connect_timeout, args.read_timeout),
    )
    spoc_client = None
    if args.spoc_config:
        spoc_client = SpocClient(http, SpocConfig.load(Path(args.spoc_config)))

    if not manifest.streams:
        print("没有登记任何流；先用 new --teacher/--ppt/--audio 指定来源")
        return 0

    failures = 0
    for entry in manifest.streams:
        target = package.path(entry.path)
        if entry.status == "complete" and target.exists() and not args.force:
            print(f"[skip] {entry.role}: 已完成")
            continue
        try:
            resolver = _make_resolver(http, session, meta, entry, spoc_client)
        except BuaaRecError as exc:
            print(f"[fail] {entry.role}: {exc}")
            failures += 1
            continue
        try:
            result = downloader.download(
                resolver,
                target,
                expected_size=None if args.force else entry.size,
                expected_sha256=None if args.force else entry.sha256,
                force=args.force,
            )
        except BuaaRecError as exc:
            entry.status = "failed"
            entry.attempts += 1
            manifest.upsert(entry)
            save_manifest(package, manifest)
            print(f"[fail] {entry.role}: {exc}")
            failures += 1
            continue

        entry.status = "complete"
        entry.size = result.size
        entry.sha256 = result.sha256
        entry.fetched_at = now_iso()
        entry.resolved_url = redact_url(result.url)
        entry.attempts += result.attempts
        manifest.upsert(entry)
        save_manifest(package, manifest)
        resumed = f"，续传自 {result.resumed_from} 字节" if result.resumed_from else ""
        print(f"[ok] {entry.role}: {result.size} 字节{resumed} -> {target}")

    print("完成" if failures == 0 else f"失败 {failures} 项")
    return 0 if failures == 0 else 1


def _llm_config(args: argparse.Namespace) -> LlmConfig | None:
    key = args.api_key or os.environ.get("BUAA_REC_API_KEY")
    if not key:
        return None
    return LlmConfig(
        base_url=args.base_url,
        api_key=key,
        model=args.model,
        timeout=args.llm_timeout,
        max_retries=args.llm_retries,
    )


def _asr_backend(args: argparse.Namespace) -> asr.Backend:
    if args.backend == "stub":
        if not args.stub_json:
            raise ConfigError("--backend stub 需要 --stub-json")
        data = json.loads(Path(args.stub_json).read_text(encoding="utf-8"))
        return asr.StubBackend(data)
    if args.backend == "faster-whisper":
        config = asr.load_asr_config(_web_root(args))
        return asr.FasterWhisperBackend(
            model=str(config.get("model") or args.asr_model),
            device=str(config.get("device") or "auto"),
            compute_type=config.get("compute_type"),
            model_path=getattr(args, "asr_model_path", None) or config.get("model_path"),
            hotwords=config.get("hotwords"),
            prompt=config.get("prompt"),
            beam_size=int(config.get("beam_size") or 5),
            condition_on_previous_text=bool(
                config.get("condition_on_previous_text", True)
            ),
            hallucination_silence_threshold=config.get(
                "hallucination_silence_threshold"
            ),
            chunk_seconds=float(config.get("chunk_seconds", 30.0)),
            chunk_vad=bool(config.get("chunk_vad", True)),
            filter_confidence=bool(config.get("filter_confidence", True)),
            no_speech_threshold=float(
                config.get("no_speech_threshold", 0.6)
            ),
            log_prob_threshold=float(config.get("log_prob_threshold", -1.0)),
            compression_ratio_threshold=float(
                config.get("compression_ratio_threshold", 2.4)
            ),
        )
    if args.backend == "funasr":
        return asr.FunAsrBackend(model=args.asr_model)
    if args.backend == "command":
        if not args.asr_command:
            raise ConfigError("--backend command 需要 --asr-command")
        return asr.CommandBackend(args.asr_command)
    raise ConfigError(f"未知 ASR 后端：{args.backend}")


def cmd_asr(args: argparse.Namespace) -> int:
    package = package_from_path(Path(args.package))
    output = asr.run(
        package, _asr_backend(args), language=args.language, force=args.force
    )
    print(f"转录完成：{output}")
    return 0


def cmd_slides(args: argparse.Namespace) -> int:
    package = package_from_path(Path(args.package))
    output = slides.run(package, fps=args.fps, force=args.force)
    print(f"PPT 提取完成：{output}")
    return 0


def cmd_board(args: argparse.Namespace) -> int:
    package = package_from_path(Path(args.package))

    def progress(detail: str, percent: float | None) -> None:
        suffix = f"  {percent:.0f}%" if percent is not None else ""
        print(f"{detail}{suffix}", flush=True)

    output = board.run(
        package, fps=args.fps, force=args.force, progress=progress
    )
    print(f"板书提取完成：{output}")
    return 0


def cmd_roi(args: argparse.Namespace) -> int:
    package = package_from_path(Path(args.package))
    if args.roi_command == "list":
        for roi in board.load_rois(package):
            print(f"{roi.get('id')}  {roi.get('label', '')}  {roi.get('polygon')}")
        return 0
    try:
        x0, y0, x1, y1 = [float(value) for value in args.box.split(",")]
    except ValueError as exc:
        raise ConfigError("--box 需要 x0,y0,x1,y1（归一化 0-1）") from exc
    path = board.add_roi(package, roi_id=args.id, box=(x0, y0, x1, y1), label=args.label)
    print(f"已保存 ROI：{path}")
    return 0


def cmd_timeline(args: argparse.Namespace) -> int:
    package = package_from_path(Path(args.package))
    output = timeline.run(package, segment_seconds=args.segment_seconds, force=args.force)
    print(f"时间轴完成：{output}")
    return 0


def cmd_material(args: argparse.Namespace) -> int:
    package = package_from_path(Path(args.package))
    config = _llm_config(args)
    if config is None:
        raise ConfigError("缺少 API Key；用 --api-key 或 BUAA_REC_API_KEY")
    if args.chapterized:
        chapter_config = LlmConfig(
            base_url=config.base_url,
            api_key=config.api_key,
            model=args.chapter_model or "deepseek-chat",
            timeout=config.timeout,
            max_retries=config.max_retries,
            backoff=config.backoff,
        )
        output, stats = chapters.run_chapterized(
            package,
            LlmClient(chapter_config),
            force=args.force,
        )
        print(f"章节化教案完成：{output}")
        print(f"来源统计：{stats}")
        return 0
    output = llm.run(
        package, LlmClient(config), force=args.force, max_segments=args.max_segments
    )
    print(f"教案完成：{output}")
    return 0


def cmd_render(args: argparse.Namespace) -> int:
    package = package_from_path(Path(args.package))
    output = render.run(package, force=args.force)
    print(f"HTML 完成：{output}")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    package = package_from_path(Path(args.package))
    options = pipeline.RunOptions(
        asr_backend=_asr_backend(args) if args.backend else None,
        language=args.language,
        fps=args.fps,
        segment_seconds=args.segment_seconds,
        llm_config=_llm_config(args),
        max_segments=args.max_segments,
        chapterized=bool(getattr(args, "chapterized", False)),
        chapter_model=str(
            getattr(args, "chapter_model", None) or "deepseek-chat"
        ),
        repair=not bool(getattr(args, "no_repair", False)),
        repair_model=str(
            getattr(args, "repair_model", None) or "deepseek-chat"
        ),
        repair_workers=int(getattr(args, "repair_workers", 8) or 8),
    )
    stages = args.stages.split(",") if args.stages else None
    results = pipeline.run(package, options=options, stages=stages, force=args.force)
    for stage, status in results.items():
        print(f"{stage}: {status}")
    return 0


def cmd_dev(args: argparse.Namespace) -> int:
    import shutil as _shutil
    import subprocess
    import threading
    import time

    import requests as _requests
    import uvicorn

    from . import webapi

    root = _web_root(args)
    root.mkdir(parents=True, exist_ok=True)
    web_dir = Path(__file__).resolve().parents[2] / "web"
    if not (web_dir / "node_modules").exists():
        raise ConfigError(f"前端依赖未安装：npm --prefix {web_dir} install")
    npm = _shutil.which("npm")
    if not npm:
        raise ConfigError("找不到 npm；请先安装 Node.js")
    _ensure_port_free(args.port)
    _ensure_port_free(args.web_port)

    app = webapi.create_app(root)
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=args.port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        try:
            if _requests.get(
                f"http://127.0.0.1:{args.port}/api/health", timeout=0.5
            ).ok:
                break
        except _requests.RequestException:
            time.sleep(0.05)

    child = subprocess.Popen(
        [npm, "--prefix", str(web_dir), "run", "dev", "--", "--port", str(args.web_port)],
        env={**os.environ, "VITE_API_TARGET": f"http://127.0.0.1:{args.port}"},
    )
    print(f"后端 http://127.0.0.1:{args.port}")
    print(f"前端 http://127.0.0.1:{args.web_port}")
    print("按 Ctrl+C 结束")
    try:
        child.wait()
    except KeyboardInterrupt:
        pass
    finally:
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
        server.should_exit = True
        thread.join(timeout=5)
    return 0


def cmd_web(args: argparse.Namespace) -> int:
    from . import webapi

    import uvicorn

    root = _web_root(args)
    root.mkdir(parents=True, exist_ok=True)
    _ensure_port_free(args.port)
    app = webapi.create_app(root)
    print(f"WebUI: http://127.0.0.1:{args.port}")
    print(f"版本: {__version__}")
    print(f"代码: {Path(webapi.__file__).resolve()}")
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    package = package_from_path(Path(args.package))
    manifest = load_manifest(package)
    ok = True
    for entry in manifest.streams:
        target = package.path(entry.path)
        if not target.exists():
            print(f"[missing] {entry.role}: {target}")
            ok = False
            continue
        size = target.stat().st_size
        if entry.size is not None and entry.size != size:
            print(f"[size] {entry.role}: {size} != {entry.size}")
            ok = False
        if entry.sha256 and sha256_file(target).lower() != entry.sha256.lower():
            print(f"[sha256] {entry.role}: 校验失败")
            ok = False
        if entry.status != "complete":
            print(f"[status] {entry.role}: {entry.status}")
            ok = False
    print("OK" if ok else "FAILED")
    return 0 if ok else 1


def cmd_ls(args: argparse.Namespace) -> int:
    root = _root(args)
    if not root.exists():
        raise ConfigError(f"数据目录不存在：{root}")
    found = False
    for meta_path in sorted(root.glob("*/*/meta.json")):
        found = True
        package = LecturePackage(meta_path.parent)
        try:
            meta = load_meta(package)
            manifest = load_manifest(package)
        except BuaaRecError as exc:
            print(f"{meta_path.parent}: 损坏（{exc}）")
            continue
        done = sum(1 for entry in manifest.streams if entry.status == "complete")
        total = len(manifest.streams)
        print(f"{meta.course.id}/{meta.lecture.id}  {meta.lecture.title}  [{done}/{total}]")
    if not found:
        print("（空）")
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    package = package_from_path(Path(args.package))
    meta = load_meta(package)
    manifest = load_manifest(package)
    print(f"课程：{meta.course.id} {meta.course.title}")
    print(f"讲次：{meta.lecture.id} {meta.lecture.title}（{meta.lecture.source}）")
    for entry in manifest.streams:
        print(f"  - {entry.role}: {entry.status}  size={entry.size}  path={entry.path}")
    return 0


def _add_spoc_session_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--cookie-file", default=None)
    parser.add_argument("--cookie", default=None)
    parser.add_argument("--header-file", default=None)


def cmd_spoc(args: argparse.Namespace) -> int:
    root = _web_root(args)
    session = load_session(
        cookie_file=args.cookie_file,
        cookie_string=args.cookie,
        header_file=args.header_file,
    )
    if not session.cookies and not session.headers:
        session = load_spoc_session(root)
    if not session.cookies and not session.headers:
        raise ConfigError(
            "未提供 SPOC 会话：用 --cookie / --cookie-file / --header-file，"
            "或先通过 WebUI 保存会话"
        )
    http = requests.Session()
    client = SpocMsaClient(http, session, endpoints=load_endpoints(root))
    args.course = extract_course_id(args.course)

    if args.spoc_command == "list":
        for item in client.list_lectures(args.course):
            print(f"{item.sub_id}\t{item.start_at}\t{item.title}")
        return 0

    package = LecturePackage.create(root, args.course, args.lecture)
    if package.meta_path.exists() and not args.force:
        raise ConfigError(f"讲次已存在：{package.root}（用 --force 覆盖）")
    package.ensure()
    downloader = Downloader(http, max_attempts=5, backoff=0.5)
    result = import_spoc_lecture(
        package,
        client,
        args.course,
        args.lecture,
        downloader,
        title=args.title,
        course_title=args.course_title,
    )
    print(f"导入完成：{result}")
    return 0


def _add_llm_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--api-key", default=None)
    parser.add_argument("--base-url", default="https://api.deepseek.com")
    parser.add_argument("--model", default="deepseek-flash")
    parser.add_argument("--llm-timeout", type=float, default=120.0)
    parser.add_argument("--llm-retries", type=int, default=3)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="buaa-rec",
        description="BUAA-spec-REC 课程录播处理（当前阶段：下载）",
    )
    parser.add_argument("--root", help="数据根目录（也可用 BUAA_REC_ROOT）")
    parser.add_argument("--verbose", "-v", action="store_true", help="输出调试日志")
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init", help="初始化数据目录")
    init.set_defaults(func=cmd_init)

    new = sub.add_parser("new", help="创建讲次包并登记来源")
    new.add_argument("--course", required=True, help="课程 ID")
    new.add_argument("--lecture", required=True, help="讲次 ID")
    new.add_argument("--title", default="", help="讲次标题")
    new.add_argument("--course-title", default="", help="课程标题")
    new.add_argument("--source", choices=("spoc", "local"), default="local")
    new.add_argument("--language", default="zh")
    new.add_argument("--teacher", default=None, help="教师流直链或页面 URL")
    new.add_argument("--ppt", default=None, help="PPT 流直链或页面 URL")
    new.add_argument("--audio", default=None, help="独立音频直链")
    new.set_defaults(func=cmd_new)

    fetch = sub.add_parser("fetch", help="下载讲次包中的资源")
    fetch.add_argument("package", help="讲次包目录")
    fetch.add_argument("--cookie-file", default=None, help="Netscape/JSON 会话文件")
    fetch.add_argument("--cookie", default=None, help="Cookie 头字符串")
    fetch.add_argument("--header-file", default=None, help="JSON 头文件（如 Authorization）")
    fetch.add_argument("--spoc-config", default=None, help="spoc.config.json 路径")
    fetch.add_argument("--retries", type=int, default=5)
    fetch.add_argument("--backoff", type=float, default=0.5)
    fetch.add_argument("--connect-timeout", type=float, default=10.0)
    fetch.add_argument("--read-timeout", type=float, default=60.0)
    fetch.add_argument("--force", action="store_true", help="强制重新下载")
    fetch.set_defaults(func=cmd_fetch)

    verify = sub.add_parser("verify", help="校验讲次包中的文件")
    verify.add_argument("package")
    verify.set_defaults(func=cmd_verify)

    ls = sub.add_parser("ls", help="列出数据目录中的讲次")
    ls.set_defaults(func=cmd_ls)

    show = sub.add_parser("show", help="显示讲次摘要")
    show.add_argument("package")
    show.set_defaults(func=cmd_show)

    asr_p = sub.add_parser("asr", help="语音识别")
    asr_p.add_argument("package")
    asr_p.add_argument(
        "--backend",
        choices=("faster-whisper", "funasr", "command", "stub"),
        default="faster-whisper",
    )
    asr_p.add_argument("--asr-model", default="small")
    asr_p.add_argument("--asr-model-path", default=None, help="本地模型目录")
    asr_p.add_argument("--asr-command", default=None)
    asr_p.add_argument("--stub-json", default=None)
    asr_p.add_argument("--language", default="zh")
    asr_p.add_argument("--force", action="store_true")
    asr_p.set_defaults(func=cmd_asr)

    slides_p = sub.add_parser("slides", help="PPT 提取")
    slides_p.add_argument("package")
    slides_p.add_argument("--fps", type=float, default=1.0)
    slides_p.add_argument("--force", action="store_true")
    slides_p.set_defaults(func=cmd_slides)

    board_p = sub.add_parser("board", help="板书提取")
    board_p.add_argument("package")
    board_p.add_argument("--fps", type=float, default=1.0)
    board_p.add_argument("--force", action="store_true")
    board_p.set_defaults(func=cmd_board)

    roi_p = sub.add_parser("roi", help="黑板 ROI 配置")
    roi_sub = roi_p.add_subparsers(dest="roi_command", required=True)
    roi_set = roi_sub.add_parser("set")
    roi_set.add_argument("package")
    roi_set.add_argument("--id", required=True)
    roi_set.add_argument("--box", required=True, help="x0,y0,x1,y1（0-1 归一化）")
    roi_set.add_argument("--label", default="")
    roi_set.set_defaults(func=cmd_roi)
    roi_list = roi_sub.add_parser("list")
    roi_list.add_argument("package")
    roi_list.set_defaults(func=cmd_roi)

    tl_p = sub.add_parser("timeline", help="构建时间轴")
    tl_p.add_argument("package")
    tl_p.add_argument("--segment-seconds", type=float, default=180.0)
    tl_p.add_argument("--force", action="store_true")
    tl_p.set_defaults(func=cmd_timeline)

    mat_p = sub.add_parser("material", help="生成教案")
    mat_p.add_argument("package")
    _add_llm_args(mat_p)
    mat_p.add_argument("--max-segments", type=int, default=None)
    mat_p.add_argument("--chapterized", action="store_true")
    mat_p.add_argument("--chapter-model", default="deepseek-chat")
    mat_p.add_argument("--force", action="store_true")
    mat_p.set_defaults(func=cmd_material)

    render_p = sub.add_parser("render", help="渲染离线 HTML")
    render_p.add_argument("package")
    render_p.add_argument("--force", action="store_true")
    render_p.set_defaults(func=cmd_render)

    run_p = sub.add_parser("run", help="按阶段顺序执行")
    run_p.add_argument("package")
    run_p.add_argument("--stages", default=None, help="逗号分隔，如 asr,slides,timeline")
    run_p.add_argument(
        "--backend",
        choices=("faster-whisper", "funasr", "command", "stub"),
        default=None,
    )
    run_p.add_argument("--asr-model", default="small")
    run_p.add_argument("--asr-model-path", default=None, help="本地模型目录")
    run_p.add_argument("--asr-command", default=None)
    run_p.add_argument("--stub-json", default=None)
    run_p.add_argument("--language", default="zh")
    run_p.add_argument("--fps", type=float, default=1.0)
    run_p.add_argument("--segment-seconds", type=float, default=180.0)
    run_p.add_argument("--max-segments", type=int, default=None)
    run_p.add_argument("--chapterized", action="store_true")
    run_p.add_argument("--chapter-model", default="deepseek-chat")
    run_p.add_argument(
        "--no-repair", action="store_true", help="关闭多模态转录修复"
    )
    run_p.add_argument("--repair-model", default="deepseek-chat")
    run_p.add_argument("--repair-workers", type=int, default=8)
    run_p.add_argument("--force", action="store_true")
    _add_llm_args(run_p)
    run_p.set_defaults(func=cmd_run)

    spoc_p = sub.add_parser("spoc", help="从 classroom.msa 导入课程")
    spoc_sub = spoc_p.add_subparsers(dest="spoc_command", required=True)
    spoc_list = spoc_sub.add_parser("list", help="列出课程下的讲次")
    spoc_list.add_argument("--course", required=True)
    _add_spoc_session_args(spoc_list)
    spoc_list.set_defaults(func=cmd_spoc)
    spoc_import = spoc_sub.add_parser("import", help="导入讲次并下载双流")
    spoc_import.add_argument("--course", required=True)
    spoc_import.add_argument("--lecture", required=True)
    spoc_import.add_argument("--title", default="")
    spoc_import.add_argument("--course-title", default="")
    spoc_import.add_argument("--force", action="store_true")
    _add_spoc_session_args(spoc_import)
    spoc_import.set_defaults(func=cmd_spoc)

    web_p = sub.add_parser("web", help="启动本地 WebUI（生产模式，单进程）")
    web_p.add_argument("--port", type=int, default=8765)
    web_p.set_defaults(func=cmd_web)

    dev_p = sub.add_parser("dev", help="开发模式：同时启动后端与 Vite")
    dev_p.add_argument("--port", type=int, default=8765)
    dev_p.add_argument("--web-port", type=int, default=5173)
    dev_p.set_defaults(func=cmd_dev)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )
    try:
        return int(args.func(args))
    except BuaaRecError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
