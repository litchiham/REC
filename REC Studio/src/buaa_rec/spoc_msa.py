"""BUAA classroom.msa.buaa.edu.cn 适配器。

契约来源：用户提供的 HAR（仅使用端点、字段名与结构；不含任何凭据）。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urljoin, urlsplit

import requests

from .acq.downloader import Downloader
from .acq.resolver import SourceRef, StaticResolver
from .acq.session import CookieRecord, Session
from .core.atomic import atomic_write_json
from .core.errors import BuaaRecError
from .core.layout import LecturePackage
from .core.manifest import (
    load_manifest,
    redact_url,
    save_manifest,
    save_meta,
)
from .core.models import CourseInfo, LectureInfo, Manifest, Meta, StreamEntry, now_iso
from .spoc_crypto import aes_encrypt


class SpocError(BuaaRecError):
    pass


class SpocAuthError(SpocError):
    pass


class SpocApiError(SpocError):
    pass


class SpocLiveNotSupported(SpocError):
    pass


@dataclass(frozen=True)
class SpocMsaEndpoints:
    catalogue: str = "https://yjapi.msa.buaa.edu.cn/courseapi/v2/course/catalogue"
    sub_info: str = (
        "https://classroom.msa.buaa.edu.cn"
        "/courseapi/v3/portal-home-setting/get-sub-info"
    )
    my_courses: str = (
        "https://classroom.msa.buaa.edu.cn"
        "/vlabpassportapi/v1/account-profile/study"
    )
    origin: str = "https://classroom.msa.buaa.edu.cn"
    spoc_origin: str = "https://spoc.buaa.edu.cn"
    spoc_semesters: str = (
        "https://spoc.buaa.edu.cn/spocnewht/component/queryXnxq"
    )
    spoc_courses: str = (
        "https://spoc.buaa.edu.cn/spocnewht/inco/ht/queryListByPage"
    )


@dataclass(frozen=True)
class MyCourse:
    """课堂平台（classroom.msa）的课程，id 是下载讲次所需的数字 ID。"""

    id: str
    title: str
    code: str = ""


def parse_my_courses(payload: Any) -> list[MyCourse]:
    params = _dict(_dict(payload).get("params"))
    result = _dict(params.get("result"))
    courses: list[MyCourse] = []
    for item in _values(result.get("models")):
        if not isinstance(item, dict):
            continue
        course_id = item.get("id")
        if not course_id:
            continue
        title = (
            item.get("title")
            or item.get("name")
            or item.get("course_name")
            or course_id
        )
        courses.append(
            MyCourse(
                str(course_id),
                str(title),
                str(item.get("course_code") or ""),
            )
        )
    return courses


@dataclass(frozen=True)
class SpocSemester:
    xnxq: str
    name: str
    current: bool = False


@dataclass(frozen=True)
class SpocCourse:
    """SPOC 学期选课列表中的课程。"""

    kcid: str
    title: str
    code: str
    teacher: str
    semester: str
    classroom_id: str | None = None

    @property
    def has_classroom(self) -> bool:
        return bool(self.classroom_id)


# “我的课程”页面的查询 SQL ID，来自前端 queryListByPage 请求。
SPOC_COURSE_SQLID = "id178694544354445a8cfabbe8d7a5dd594c9669eefbd"


def parse_semesters(payload: Any) -> list[SpocSemester]:
    semesters: list[SpocSemester] = []
    for item in _values(_dict(payload).get("content")):
        if not isinstance(item, dict):
            continue
        xnxq = str(item.get("xnxq") or "").strip()
        if not xnxq:
            continue
        name = str(item.get("xnxqmc") or xnxq)
        current = str(item.get("sfdqxq") or "") == "1"
        semesters.append(SpocSemester(xnxq=xnxq, name=name, current=current))
    return semesters


def parse_semester_courses(payload: Any) -> list[SpocCourse]:
    content = _dict(_dict(payload).get("content"))
    courses: list[SpocCourse] = []
    for item in _values(content.get("list")):
        if not isinstance(item, dict):
            continue
        kcid = str(item.get("kcid") or "").strip()
        if not kcid:
            continue
        courses.append(
            SpocCourse(
                kcid=kcid,
                title=str(item.get("kcmc") or kcid),
                code=str(item.get("jw_kcdm") or ""),
                teacher=str(item.get("skjs") or ""),
                semester=str(item.get("xnxq") or ""),
            )
        )
    return courses




@dataclass(frozen=True)
class CatalogueLecture:
    sub_id: str
    title: str
    start_at: str
    teacher_url: str | None
    duration: float | None
    thumbnail: str | None
    has_recording: bool = False
    status: str = ""


@dataclass(frozen=True)
class LectureStreams:
    teacher: str | None
    ppt: str | None
    thumbnail: str | None
    course_title: str | None = None


def extract_course_id(value: str) -> str:
    """接受纯课程 ID 或完整课堂页 URL，取出 course_id。"""
    text = (value or "").strip()
    if not text:
        return ""
    if "course_id=" in text:
        values = parse_qs(urlsplit(text).query).get("course_id")
        if values:
            return values[0].strip()
    return text


def build_media_headers(origin: str) -> dict[str, str]:
    base = origin.rstrip("/")
    return {"Referer": f"{base}/livingroom", "Origin": base}


def parse_curl_headers(text: str) -> dict[str, str]:
    """从 Chrome 的 Copy as cURL（bash/cmd）中提取请求头，键名统一小写。"""
    headers: dict[str, str] = {}
    pattern = re.compile(r"""(?:-H|--header)\s+(['"])(.*?)\1""", re.S)
    for match in pattern.finditer(text or ""):
        raw = match.group(2)
        if ":" not in raw:
            continue
        name, value = raw.split(":", 1)
        name = name.strip().lower()
        if name:
            headers[name] = value.strip()
    return headers


def _content_dict(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _values(value: Any) -> list:
    """接口有时返回 list，有时返回 PHP 关联数组（dict），统一成 list。"""
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        return list(value.values())
    return []


def is_live_payload(payload: Any) -> bool:
    data = _dict(_dict(payload).get("data"))
    live = data.get("live_url")
    return isinstance(live, dict) and bool(live)


def parse_catalogue(payload: Any) -> list[CatalogueLecture]:
    if not isinstance(payload, dict):
        return []
    data = _values(_dict(payload.get("result")).get("data"))
    lectures: list[CatalogueLecture] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        content = _content_dict(item.get("content"))
        save = _dict(content.get("save_playback"))
        playback = _dict(content.get("playback"))
        teacher = save.get("contents") or playback.get("url")
        duration = save.get("contents_duration")
        lectures.append(
            CatalogueLecture(
                sub_id=str(item.get("sub_id", "")),
                title=str(item.get("title", "")),
                start_at=str(item.get("start_at", "")),
                teacher_url=teacher if isinstance(teacher, str) and teacher else None,
                duration=(
                    float(duration)
                    if isinstance(duration, (int, float)) and not isinstance(duration, bool)
                    else None
                ),
                thumbnail=(
                    item.get("pic")
                    if isinstance(item.get("pic"), str) and item.get("pic")
                    else None
                ),
                has_recording=bool(isinstance(teacher, str) and teacher),
                status=str(item.get("status", "")),
            )
        )
    return lectures


def parse_sub_info(payload: Any) -> LectureStreams:
    data = _dict(_dict(payload).get("data"))
    teacher: str | None = None
    ppt: str | None = None
    thumb: str | None = None

    segments = _values(data.get("segment_video_list"))
    if segments:
        segment = _dict(segments[0])
        teacher_list = _dict(segment.get("teacher_list"))
        ppt_list = _dict(segment.get("ppt_list"))
        teacher = teacher_list.get("preview_url") or None
        thumb = teacher_list.get("thumb") or None
        ppt = ppt_list.get("preview_url") or None

    if not teacher:
        content = _content_dict(data.get("content"))
        save = _dict(content.get("save_playback"))
        playback = _dict(content.get("playback"))
        teacher = save.get("contents") or playback.get("url") or None

    videos = _values(data.get("video_list"))
    if videos:
        for video in videos:
            if not isinstance(video, dict):
                continue
            url = video.get("preview_url")
            if not isinstance(url, str) or not url:
                continue
            low = url.lower()
            if ("/ppt" in low or "ppt202" in low) and not ppt:
                ppt = url
            elif ("/teache" in low or "teacher" in low) and not teacher:
                teacher = url
                thumb = thumb or video.get("thumb")

    if not teacher:
        playurl = _values(data.get("playurl"))
        if playurl and isinstance(playurl[0], str) and playurl[0]:
            teacher = playurl[0]

    raw_title = data.get("course_title")
    course_title = (
        raw_title
        if isinstance(raw_title, str) and raw_title.strip()
        else None
    )

    return LectureStreams(
        teacher=teacher,
        ppt=ppt,
        thumbnail=thumb,
        course_title=course_title,
    )


class SpocMsaClient:
    def __init__(
        self,
        http: requests.Session,
        session: Session,
        *,
        endpoints: SpocMsaEndpoints | None = None,
        timeout: tuple[float, float] = (10.0, 60.0),
    ) -> None:
        self.http = http
        self.session = session
        self.endpoints = endpoints or SpocMsaEndpoints()
        self.timeout = timeout

    def _get(self, url: str, params: dict[str, str]) -> Any:
        self.session.apply(self.http, url)
        try:
            response = self.http.get(
                url,
                params=params,
                timeout=self.timeout,
                headers=build_media_headers(self.endpoints.origin),
            )
        except requests.RequestException as exc:
            raise SpocError(f"请求失败：{exc}") from exc
        if response.status_code in (401, 403):
            raise SpocAuthError("会话无效或已过期；请重新导入 Cookie / Headers")
        if response.status_code >= 400:
            raise SpocApiError(f"接口返回 HTTP {response.status_code}")
        try:
            # 不使用 response.json()：部分接口没有 charset，requests 可能猜错编码。
            payload = json.loads(response.content.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise SpocApiError("接口返回非 JSON") from exc
        if isinstance(payload, dict) and payload.get("success") is False:
            message = payload.get("message") or payload.get("msg") or "接口返回失败"
            raise SpocApiError(str(message))
        return payload

    def list_my_courses(self) -> list[MyCourse]:
        courses: list[MyCourse] = []
        page = 1
        while page <= 10:
            payload = self._get(
                self.endpoints.my_courses,
                {"page": str(page), "per-page": "100"},
            )
            batch = parse_my_courses(payload)
            courses.extend(batch)
            result = _dict(_dict(_dict(payload).get("params")).get("result"))
            total = result.get("total")
            if (
                not batch
                or not isinstance(total, int)
                or isinstance(total, bool)
                or len(courses) >= total
            ):
                break
            page += 1
        return courses

    def _spoc_headers(self) -> dict[str, str]:
        raw = (
            self.session.headers.get("Token")
            or self.session.headers.get("token")
            or ""
        )
        token = ""
        if raw:
            token = raw if raw.startswith("Inco-") else f"Inco-{raw}"
        role = (
            self.session.headers.get("RoleCode")
            or self.session.headers.get("rolecode")
            or "01"
        )
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Content-Type": "application/json;charset=UTF-8",
            "X-Requested-With": "XMLHttpRequest",
            "Origin": self.endpoints.spoc_origin,
            "Referer": f"{self.endpoints.spoc_origin}/spocnew/common/wdkckp",
            "RoleCode": role,
        }
        if token:
            headers["Token"] = token
        return headers

    def _spoc_payload(self, response: requests.Response) -> Any:
        try:
            data = json.loads(response.content.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            if response.status_code in (401, 403):
                raise SpocAuthError(
                    "SPOC 会话无效或已过期；请重新登录"
                ) from exc
            raise SpocApiError(
                f"SPOC 接口返回非 JSON（HTTP {response.status_code}）"
            ) from exc
        if not isinstance(data, dict):
            raise SpocApiError("SPOC 接口返回格式异常")
        code = data.get("code")
        if code in (401, 403) or response.status_code in (401, 403):
            raise SpocAuthError("SPOC 会话无效或已过期；请重新登录")
        if code not in (None, 200, "200") and data.get("success") is not True:
            message = data.get("msg") or data.get("message") or "SPOC 接口返回失败"
            raise SpocApiError(str(message))
        return data

    def _refresh_token(self) -> bool:
        refresh = (self.session.refresh_token or "").strip()
        if not refresh:
            return False
        url = (
            self.endpoints.spoc_origin.rstrip("/")
            + "/spocnewht/sys/refreshToken"
        )
        try:
            response = self.http.post(
                url,
                json={"refreshToken": refresh},
                headers=self._spoc_headers(),
                timeout=self.timeout,
            )
            data = json.loads(response.content.decode("utf-8"))
        except (
            requests.RequestException,
            UnicodeDecodeError,
            json.JSONDecodeError,
        ):
            return False
        content = _dict(_dict(data).get("content"))
        token = content.get("token")
        if not token:
            return False
        self.session.headers["Token"] = f"Inco-{token}"
        new_refresh = content.get("refreshToken")
        if new_refresh:
            self.session.refresh_token = str(new_refresh)
        return True

    def _post_spoc(self, url: str, payload: dict[str, Any] | None) -> Any:
        self.session.apply(self.http, url)
        for attempt in (1, 2):
            try:
                response = self.http.post(
                    url,
                    json=payload,
                    headers=self._spoc_headers(),
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                raise SpocError(f"请求失败：{exc}") from exc
            try:
                return self._spoc_payload(response)
            except SpocAuthError:
                if attempt == 1 and self._refresh_token():
                    continue
                raise

    def _get_spoc(
        self, url: str, params: dict[str, Any] | None = None
    ) -> Any:
        self.session.apply(self.http, url)
        for attempt in (1, 2):
            try:
                response = self.http.get(
                    url,
                    params=params,
                    headers=self._spoc_headers(),
                    timeout=self.timeout,
                )
            except requests.RequestException as exc:
                raise SpocError(f"请求失败：{exc}") from exc
            try:
                return self._spoc_payload(response)
            except SpocAuthError:
                if attempt == 1 and self._refresh_token():
                    continue
                raise

    def list_semesters(self) -> list[SpocSemester]:
        return parse_semesters(
            self._post_spoc(self.endpoints.spoc_semesters, None)
        )

    def list_semester_courses(
        self, semester: str, *, page_size: int = 100
    ) -> list[SpocCourse]:
        semester = (semester or "").strip()
        if not semester:
            raise SpocError("学期不能为空")
        courses: list[SpocCourse] = []
        page = 1
        while page <= 20:
            body = {
                "sqlid": SPOC_COURSE_SQLID,
                "xnxq": semester,
                "kcmc": "",
                "pageNum": page,
                "pageSize": page_size,
            }
            encrypted = aes_encrypt(
                json.dumps(
                    body, ensure_ascii=False, separators=(",", ":")
                )
            )
            payload = self._post_spoc(
                self.endpoints.spoc_courses, {"param": encrypted}
            )
            batch = parse_semester_courses(payload)
            courses.extend(batch)
            content = _dict(_dict(payload).get("content"))
            total = content.get("total")
            pages = content.get("pages")
            if not batch:
                break
            if (
                isinstance(total, int)
                and not isinstance(total, bool)
                and len(courses) >= total
            ):
                break
            if (
                isinstance(pages, int)
                and not isinstance(pages, bool)
                and page >= pages
            ):
                break
            page += 1
        return courses

    def resolve_classroom_course_id(self, kcid: str) -> str | None:
        """解析 SPOC 课程对应的课堂数字 course_id；无录播返回 None。

        链路与前端“课程直录播”一致：
        queryRwhList -> getHxyTimestampAndSignature2 -> ktsl_url 302 的 course_id。
        签名参数含用户信息，只在内存中拼接，不记录、不返回。
        """
        kcid = (kcid or "").strip()
        if not kcid:
            return None
        base = self.endpoints.spoc_origin.rstrip("/") + "/spocnewht"
        rows = _values(
            _dict(
                self._get_spoc(
                    f"{base}/lbsp/queryRwhList", {"kcid": kcid}
                )
            ).get("content")
        )
        if not rows:
            return None
        rwh = str(_dict(rows[0]).get("RWH") or "").strip()
        if not rwh:
            return None
        signature = _dict(
            _dict(
                self._get_spoc(
                    f"{base}/yun/getHxyTimestampAndSignature2",
                    {"kcid": kcid, "rwh": rwh, "type": "", "isxs": 0},
                )
            ).get("content")
        )
        ktsl = signature.get("ktsl_url")
        if not isinstance(ktsl, str) or not ktsl:
            return None
        params = {
            key: str(signature[key])
            for key in (
                "bind_id",
                "username",
                "realname",
                "tenant_code",
                "timestamp",
                "signature",
                "allow_live",
            )
            if signature.get(key) is not None
        }
        self.session.apply(self.http, ktsl)
        try:
            response = self.http.get(
                ktsl,
                params=params,
                headers=self._spoc_headers(),
                timeout=self.timeout,
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            raise SpocError(f"请求失败：{exc}") from exc
        if response.status_code in (401, 403):
            raise SpocAuthError("SPOC 会话无效或已过期；请重新登录")
        if response.status_code >= 400:
            raise SpocApiError(
                f"课堂链接解析失败（HTTP {response.status_code}）"
            )
        location = response.headers.get("Location") or ""
        if not location:
            return None
        values = parse_qs(urlsplit(urljoin(ktsl, location)).query).get(
            "course_id"
        )
        return values[0].strip() if values else None

    def list_lectures(self, course_id: str) -> list[CatalogueLecture]:
        return parse_catalogue(
            self._get(self.endpoints.catalogue, {"course_id": course_id})
        )

    def resolve_streams(self, course_id: str, sub_id: str) -> LectureStreams:
        payload = self._get(
            self.endpoints.sub_info,
            {"course_id": course_id, "sub_id": sub_id},
        )
        streams = parse_sub_info(payload)
        if not streams.teacher and not streams.ppt and is_live_payload(payload):
            raise SpocLiveNotSupported(
                "该讲次是直播且尚未生成回放；请选择已录播的讲次"
            )
        return streams


SPOC_SESSION_FILE = "spoc_session.json"


def save_spoc_session(root: Path, session: Session) -> Path:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    path = root / SPOC_SESSION_FILE
    atomic_write_json(
        path,
        {
            "cookies": [
                {
                    "name": cookie.name,
                    "value": cookie.value,
                    "domain": cookie.domain,
                    "path": cookie.path,
                }
                for cookie in session.cookies
            ],
            "headers": dict(session.headers),
            "refresh_token": session.refresh_token,
        },
    )
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return path


def load_spoc_session(root: Path) -> Session:
    path = Path(root) / SPOC_SESSION_FILE
    if not path.exists():
        return Session()
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return Session()
    if not isinstance(data, dict):
        return Session()
    cookies = [
        CookieRecord(
            name=str(item.get("name", "")),
            value=str(item.get("value", "")),
            domain=str(item.get("domain", "")),
            path=str(item.get("path", "/")),
        )
        for item in data.get("cookies", [])
        if isinstance(item, dict) and item.get("name")
    ]
    headers = {
        str(key): str(value)
        for key, value in (data.get("headers") or {}).items()
        if value is not None
    }
    return Session(
        cookies=cookies,
        headers=headers,
        refresh_token=str(data.get("refresh_token") or ""),
    )


def load_endpoints(root: Path) -> SpocMsaEndpoints:
    path = Path(root) / "spoc.config.json"
    if not path.exists():
        return SpocMsaEndpoints()
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return SpocMsaEndpoints()
    if not isinstance(data, dict):
        return SpocMsaEndpoints()
    default = SpocMsaEndpoints()
    return SpocMsaEndpoints(
        catalogue=str(data.get("catalogue") or default.catalogue),
        sub_info=str(data.get("sub_info") or default.sub_info),
        my_courses=str(data.get("my_courses") or default.my_courses),
        origin=str(data.get("origin") or default.origin),
        spoc_origin=str(data.get("spoc_origin") or default.spoc_origin),
        spoc_semesters=str(
            data.get("spoc_semesters") or default.spoc_semesters
        ),
        spoc_courses=str(data.get("spoc_courses") or default.spoc_courses),
    )


def import_lecture(
    package: LecturePackage,
    client: SpocMsaClient,
    course_id: str,
    sub_id: str,
    downloader: Downloader,
    *,
    title: str = "",
    course_title: str = "",
    progress: Callable[[str, int, int | None], None] | None = None,
    should_stop: Callable[[], bool] | None = None,
) -> dict[str, str]:
    streams = client.resolve_streams(course_id, sub_id)
    if not (streams.teacher or streams.ppt):
        raise SpocError(f"讲次 {sub_id} 没有可用媒体")
    resolved_course_title = course_title or streams.course_title or course_id
    save_meta(
        package,
        Meta(
            course=CourseInfo(course_id, resolved_course_title),
            lecture=LectureInfo(sub_id, title or sub_id, source="spoc"),
        ),
    )
    try:
        manifest = load_manifest(package)
    except BuaaRecError:
        manifest = Manifest(lecture_id=sub_id)
    headers = build_media_headers(client.endpoints.origin)
    results: dict[str, str] = {}
    for role, url in (("teacher", streams.teacher), ("ppt", streams.ppt)):
        if not url:
            continue
        existing = manifest.get(role)
        if (
            existing is not None
            and existing.status == "complete"
            and package.path(existing.path).exists()
        ):
            results[role] = "complete"
            continue

        def role_progress(
            written: int,
            total: int | None,
            _role: str = role,
        ) -> None:
            if progress is not None:
                progress(_role, written, total)

        result = downloader.download(
            StaticResolver(SourceRef(url=url, headers=headers)),
            package.stream_path(role),
            progress=role_progress,
            should_stop=should_stop,
        )
        manifest.upsert(
            StreamEntry(
                role=role,
                path=package.relative(result.path),
                status="complete",
                size=result.size,
                sha256=result.sha256,
                fetched_at=now_iso(),
                page_url=url,
                resolved_url=redact_url(url),
            )
        )
        save_manifest(package, manifest)
        results[role] = "complete"
    return results
