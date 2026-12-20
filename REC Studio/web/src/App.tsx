import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { MouseEvent, ReactNode } from "react";
import { api } from "./api";
import CatalogBrowser from "./CatalogBrowser";
import type {
  AppConfig,
  CourseSummary,
  FileItem,
  LectureDetail,
  LectureSummary,
  Roi,
  SpocCourse,
  SpocLecture,
  SpocSemester,
  SpocSession,
  TaskStatus,
} from "./types";

type Tab = "work" | "artifacts";
type ImportMode = "spoc" | "local";

type PreflightIssue = {
  stage: "asr" | "board" | "material";
  skipKey: string;
  title: string;
  detail: string;
};

const STAGE_LABELS: Record<string, string> = {
  acq: "下载资源",
  asr: "语音识别",
  slides: "PPT 提取",
  board: "板书提取",
  repair: "转录修复",
  timeline: "时间轴",
  material: "教案生成",
  render: "渲染 HTML",
};

const FLOW = [
  { id: "acq", label: "下载资源", desc: "教师流 / PPT 流" },
  { id: "asr", label: "语音识别", desc: "本地 faster-whisper" },
  { id: "slides", label: "PPT 提取", desc: "去重并保留动画" },
  { id: "board", label: "板书提取", desc: "ROI 裁剪与去重" },
  { id: "repair", label: "转录修复", desc: "投影 + 多模态复原" },
  { id: "timeline", label: "时间轴", desc: "对齐语音/PPT/板书" },
  { id: "material", label: "教案生成", desc: "多模态 LLM" },
  { id: "render", label: "渲染 HTML", desc: "离线可读" },
];

const ARTIFACT_ORDER = ["原始资源", "转录", "PPT", "板书", "时间轴", "教案", "元数据"];

function stageLabel(stage?: string | null): string {
  if (!stage) return "处理中";
  return STAGE_LABELS[stage] ?? stage;
}

function formatStart(value: string): string {
  if (/^\d{9,}$/.test(value)) {
    return new Date(Number(value) * 1000).toLocaleString("zh-CN", {
      hour12: false,
    });
  }
  return value;
}

function fmtSize(n: number | null): string {
  if (n === null) return "-";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

const STATUS_LABELS: Record<string, string> = {
  complete: "已完成",
  running: "进行中",
  failed: "失败",
  pending: "未开始",
  skipped: "已跳过",
};

function Badge({ status }: { status?: string | null }) {
  const value = status || "pending";
  return (
    <span className={`badge ${value}`}>
      {STATUS_LABELS[value] || value}
    </span>
  );
}

function groupOf(path: string): string {
  if (path.startsWith("raw/")) return "原始资源";
  if (path.startsWith("transcript/")) return "转录";
  if (path.startsWith("slides/")) return "PPT";
  if (path.startsWith("board/")) return "板书";
  if (path.startsWith("material/")) return "教案";
  if (path === "timeline.json") return "时间轴";
  return "元数据";
}

function isImage(path: string): boolean {
  return /\.(png|jpe?g|webp)$/i.test(path);
}

export default function App() {
  const [selected, setSelected] = useState<{ course: string; lecture: string } | null>(null);
  const [detail, setDetail] = useState<LectureDetail | null>(null);
  const [tab, setTab] = useState<Tab>("work");
  const [activeStage, setActiveStage] = useState<string>("asr");
  const [error, setError] = useState("");
  const [versionWarning, setVersionWarning] = useState("");
  const [files, setFiles] = useState<FileItem[]>([]);
  const [rois, setRois] = useState<Roi[]>([]);
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [preflight, setPreflight] = useState<PreflightIssue[] | null>(null);
  const [buildSkips, setBuildSkips] = useState<Set<string>>(new Set());
  const [taskId, setTaskId] = useState("");
  const [task, setTask] = useState<TaskStatus | null>(null);
  const [backend, setBackend] = useState("faster-whisper");
  const [stubJson, setStubJson] = useState("");
  const [fps, setFps] = useState(1);
  const [segmentSeconds, setSegmentSeconds] = useState(180);
  const [maxSegments, setMaxSegments] = useState<number | null>(null);
  const [chapterized, setChapterized] = useState(true);
  const [frameTime, setFrameTime] = useState(0);
  const [roiId, setRoiId] = useState("r1");
  const [draft, setDraft] = useState<{ x0: number; y0: number; x1: number; y1: number } | null>(null);
  const [apiKey, setApiKey] = useState("");
  const [storageRoot, setStorageRoot] = useState("");
  const [storageMessage, setStorageMessage] = useState("");
  const [showMaterial, setShowMaterial] = useState(false);
  const [expandedGroups, setExpandedGroups] = useState<Record<string, boolean>>({});
  const [importMode] = useState<ImportMode>("local");
  const [showNew, setShowNew] = useState(false);
  const [catalogOpen, setCatalogOpen] = useState(false);
  const [expandedCourse, setExpandedCourse] = useState<string | null>(null);
  const [allLectures, setAllLectures] = useState<LectureSummary[]>([]);
  const [newCourse, setNewCourse] = useState("");
  const [newCourseTitle, setNewCourseTitle] = useState("");
  const [newLecture, setNewLecture] = useState("");
  const [newTitle, setNewTitle] = useState("");
  const [teacherFile, setTeacherFile] = useState<File | null>(null);
  const [pptFile, setPptFile] = useState<File | null>(null);
  const [spocInfo, setSpocInfo] = useState<SpocSession | null>(null);
  const [spocCurl, setSpocCurl] = useState("");
  const [spocCookie, setSpocCookie] = useState("");
  const [spocUser, setSpocUser] = useState("");
  const [spocPassword, setSpocPassword] = useState("");
  const [spocTenant, setSpocTenant] = useState("");
  const [spocCourse, setSpocCourse] = useState("");
  const [spocCourseTitle, setSpocCourseTitle] = useState("");
  const [spocList, setSpocList] = useState<SpocLecture[]>([]);
  const [spocMessage, setSpocMessage] = useState("");
  const [semesters, setSemesters] = useState<SpocSemester[]>([]);
  const [semester, setSemester] = useState("");
  const [semesterCourses, setSemesterCourses] = useState<SpocCourse[]>([]);
  const [semesterError, setSemesterError] = useState("");
  const drawing = useRef(false);

  const refreshCourses = useCallback(async (): Promise<CourseSummary[]> => {
    try {
      const list = await api.courses();
      setError("");
      return list;
    } catch (e) {
      setError(`无法连接后端：${String(e)}。请运行 buaa-rec web 或 buaa-rec dev。`);
      return [];
    }
  }, []);

  const refreshLibrary = useCallback(async () => {
    try {
      setAllLectures(await api.lectures());
    } catch {
      // 后端不可用时由主错误条提示，书架保持为空。
    }
  }, []);

  useEffect(() => {
    void refreshLibrary();
  }, [refreshLibrary]);

  const loadDetail = useCallback(async (course: string, lecture: string) => {
    try {
      setDetail(await api.detail(course, lecture));
    } catch (e) {
      setError(String(e));
    }
  }, []);

  useEffect(() => {
    void refreshCourses();
  }, [refreshCourses]);

  useEffect(() => {
    void api
      .health()
      .then((info) => {
        if (!info.features?.includes("spoc-semesters")) {
          setVersionWarning(
            `后端版本过旧（${info.version}，缺少 SPOC 学期接口）。` +
              "请关闭旧的 buaa-rec web 进程后重新启动。"
          );
        }
      })
      .catch(() => {
        // 连接失败由 refreshCourses 统一提示
      });
  }, []);

  useEffect(() => {
    if (!selected) return;
    setFrameTime(0);
    setActiveStage("asr");
    void loadDetail(selected.course, selected.lecture);
  }, [selected, loadDetail]);

  useEffect(() => {
    if (!selected) {
      setRois([]);
      return;
    }
    void api
      .rois(selected.course, selected.lecture)
      .then((r) => setRois(r.rois))
      .catch(() => setRois([]));
  }, [selected]);

  useEffect(() => {
    if (!showNew) return;
    void api.spocSession().then(setSpocInfo).catch(() => setSpocInfo(null));
  }, [showNew]);

  useEffect(() => {
    if (!showNew || !spocInfo?.configured) {
      setSemesters([]);
      setSemester("");
      return;
    }
    let active = true;
    setSemesterError("");
    void api
      .spocSemesters()
      .then((list) => {
        if (!active) return;
        setSemesters(list);
        const current = list.find((item) => item.current) ?? list[0];
        setSemester(current?.xnxq ?? "");
      })
      .catch((e) => {
        if (active) setSemesterError(String(e));
      });
    return () => {
      active = false;
    };
  }, [showNew, spocInfo]);

  useEffect(() => {
    if (!showNew || !spocInfo?.configured || !semester) {
      setSemesterCourses([]);
      return;
    }
    let active = true;
    setSemesterError("");
    setSpocCourse("");
    setSpocCourseTitle("");
    setSpocList([]);
    setSpocMessage("");
    void api
      .spocCourses(semester)
      .then((list) => {
        if (active) setSemesterCourses(list);
      })
      .catch((e) => {
        if (active) setSemesterError(String(e));
      });
    return () => {
      active = false;
    };
  }, [showNew, spocInfo, semester]);

  useEffect(() => {
    if (tab !== "artifacts" || !selected) return;
    void api.files(selected.course, selected.lecture).then(setFiles).catch((e) => setError(String(e)));
  }, [tab, selected]);

  useEffect(() => {
    if (activeStage !== "board" || !selected) return;
    void api.rois(selected.course, selected.lecture).then((r) => setRois(r.rois)).catch((e) => setError(String(e)));
  }, [activeStage, selected]);

  useEffect(() => {
    if (activeStage !== "material") return;
    void api.config().then(setConfig).catch((e) => setError(String(e)));
  }, [activeStage]);

  useEffect(() => {
    void api.config().then(setConfig).catch(() => {
      // Build 摘要里显示“未配置”即可，不阻塞页面。
    });
    void api.storage().then((info) => setStorageRoot(info.root)).catch(() => {});
  }, []);

  useEffect(() => {
    if (!taskId || task?.status !== "running") return;
    let active = true;
    const tick = async () => {
      try {
        const next = await api.task(taskId);
        if (!active) return;
        setTask(next);
        if (next.status !== "running") {
          void refreshCourses();
          void refreshLibrary();
          if (selected) {
            void loadDetail(selected.course, selected.lecture);
            void api.files(selected.course, selected.lecture).then(setFiles);
          }
        }
      } catch (e) {
        if (active) setError(String(e));
      }
    };
    void tick();
    const timer = window.setInterval(tick, 1200);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, [taskId, task?.status, selected, refreshCourses, refreshLibrary, loadDetail]);

  const startRun = async (stages: string[] | null) => {
    if (!selected) return;
    try {
      const result = await api.run(selected.course, selected.lecture, {
        stages,
        backend: backend || null,
        stub_json: backend === "stub" ? stubJson : undefined,
        fps,
        segment_seconds: segmentSeconds,
        max_segments: maxSegments,
        chapterized,
      });
      setTaskId(result.task_id);
      setTask({
        status: "running",
        progress: { stage: stages?.[0] ?? "asr", detail: "排队" },
      });
      setError("");
    } catch (e) {
      setError(String(e));
    }
  };

  const requestBuild = () => {
    if (!selected || !detail) return;
    const streams = detail.manifest.streams;
    const hasTeacher = streams.some(
      (s) => s.role === "teacher" && s.status === "complete"
    );
    const hasPpt = streams.some(
      (s) => s.role === "ppt" && s.status === "complete"
    );
    if (!hasTeacher && !hasPpt) {
      setError("没有可用的媒体流，无法开始构建。");
      return;
    }

    const issues: PreflightIssue[] = [];
    if (!backend) {
      issues.push({
        stage: "asr",
        skipKey: "asr",
        title: "未选择语音识别后端",
        detail: "可以先去设置后端，或本次显式跳过语音识别。",
      });
    }
    if (
      hasTeacher &&
      rois.length === 0 &&
      statusOf("board") !== "complete"
    ) {
      issues.push({
        stage: "board",
        skipKey: "board",
        title: "未框选黑板 ROI",
        detail: "板书提取需要先框选黑板区域；可以先去设置，或本次显式跳过板书。",
      });
    }
    if (config && !config.has_key) {
      issues.push({
        stage: "material",
        skipKey: "material",
        title: "未配置模型 API Key",
        detail: "教案生成需要 API Key；可以先去配置，或本次显式跳过教案与渲染。",
      });
    }

    if (issues.length > 0) {
      setBuildSkips(new Set());
      setPreflight(issues);
      return;
    }
    setBuildSkips(new Set());
    void startRun(buildStages(new Set()));
  };

  const toggleBuildSkip = (issue: PreflightIssue) => {
    setBuildSkips((previous) => {
      const next = new Set(previous);
      if (next.has(issue.skipKey)) {
        next.delete(issue.skipKey);
      } else {
        next.add(issue.skipKey);
      }
      return next;
    });
  };

  const createLecture = async () => {
    const form = new FormData();
    form.append("course", newCourse);
    form.append("course_title", newCourseTitle);
    form.append("lecture", newLecture);
    form.append("title", newTitle);
    if (teacherFile) form.append("teacher", teacherFile);
    if (pptFile) form.append("ppt", pptFile);
    try {
      const result = await api.createLecture(form);
      setShowNew(false);
      setNewLecture("");
      setNewTitle("");
      setTeacherFile(null);
      setPptFile(null);
      await refreshCourses();
      await refreshLibrary();
      setSelected({ course: result.course, lecture: result.lecture });
    } catch (e) {
      setError(String(e));
    }
  };

  const loginSpoc = async () => {
    try {
      const result = await api.spocLogin({
        username: spocUser.trim(),
        password: spocPassword,
      });
      setSpocInfo({
        configured: result.configured,
        cookie_count: 0,
        headers: result.headers,
        spoc_token: result.spoc_token,
      });
      setSpocPassword("");
      setSpocMessage(
        result.spoc_token
          ? "登录成功，已按学期加载课程"
          : `课堂平台登录成功；SPOC 课程列表未就绪：${result.warning || "未取得 Token"}`
      );
    } catch (e) {
      setSpocMessage(String(e));
    }
  };

  const importSpocCurl = async () => {
    try {
      await api.saveSpocSession({ curl: spocCurl });
      setSpocInfo(await api.spocSession());
      setSpocMessage("已从 cURL 导入会话");
    } catch (e) {
      setSpocMessage(String(e));
    }
  };

  const saveSpoc = async () => {
    const headers: Record<string, string> = {};
    if (spocUser.trim()) headers["username"] = spocUser.trim();
    if (spocTenant.trim()) headers["tenant-id"] = spocTenant.trim();
    try {
      const result = await api.saveSpocSession({ cookie: spocCookie, headers });
      setSpocInfo({
        configured: result.configured,
        cookie_count: 0,
        headers: Object.keys(headers),
      });
      setSpocMessage("会话已保存");
    } catch (e) {
      setSpocMessage(String(e));
    }
  };

  const loadSpoc = async (course?: string, title?: string) => {
    const target = (course ?? spocCourse).trim();
    if (!target) return;
    setSpocCourse(target);
    setSpocCourseTitle(title || "");
    try {
      setSpocList(await api.spocLectures(target));
      setSpocMessage("");
    } catch (e) {
      setSpocMessage(String(e));
    }
  };

  const openSpocCourse = async (course: SpocCourse) => {
    setSpocMessage("");
    setSpocCourse("");
    setSpocCourseTitle("");
    setSpocList([]);
    let courseId = course.classroom_id || "";
    if (!courseId) {
      setSpocMessage("正在解析课堂录像…");
      try {
        const resolved = await api.spocResolve(course.kcid);
        if (!resolved.course_id) {
          setSpocMessage(`${course.title} 暂无课堂录播`);
          return;
        }
        courseId = resolved.course_id;
      } catch (e) {
        setSpocMessage(String(e));
        return;
      }
    }
    await loadSpoc(courseId, course.title);
  };

  const importSpoc = async (lecture: SpocLecture) => {
    try {
      const result = await api.spocImport({
        course: spocCourse.trim(),
        lecture: lecture.sub_id,
        title: lecture.title,
      });
      setTaskId(result.task_id);
      setTask({
        status: "running",
        progress: { stage: "acq", detail: "下载中" },
      });
      setShowNew(false);
      setSelected({ course: spocCourse.trim(), lecture: lecture.sub_id });
    } catch (e) {
      setSpocMessage(String(e));
    }
  };

  const deleteLecture = async () => {
    if (!selected) return;
    const label = `${selected.course} / ${selected.lecture}`;
    if (!window.confirm(`确定删除讲次 ${label}？原始视频和所有产物都会被删除。`)) {
      return;
    }
    try {
      await api.deleteLecture(selected.course, selected.lecture);
      setSelected(null);
      setDetail(null);
      setFiles([]);
      await refreshCourses();
      await refreshLibrary();
    } catch (e) {
      setError(String(e));
    }
  };

  const saveConfig = async () => {
    if (!config) return;
    try {
      const saved = await api.saveConfig({
        base_url: config.base_url,
        model: config.model,
        api_key: apiKey || undefined,
      });
      setConfig({ ...config, has_key: saved.has_key });
      setApiKey("");
    } catch (e) {
      setError(String(e));
    }
  };

  const saveStorage = async () => {
    try {
      const saved = await api.saveStorage(storageRoot);
      setStorageRoot(saved.root);
      setStorageMessage("已保存，重启 Studio 后生效");
    } catch (e) {
      setStorageMessage(String(e));
    }
  };

  const norm = (event: MouseEvent<HTMLDivElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    return {
      x: Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width)),
      y: Math.min(1, Math.max(0, (event.clientY - rect.top) / rect.height)),
    };
  };
  const onDown = (event: MouseEvent<HTMLDivElement>) => {
    const p = norm(event);
    drawing.current = true;
    setDraft({ x0: p.x, y0: p.y, x1: p.x, y1: p.y });
  };
  const onMove = (event: MouseEvent<HTMLDivElement>) => {
    if (!drawing.current || !draft) return;
    const p = norm(event);
    setDraft({ ...draft, x1: p.x, y1: p.y });
  };
  const onUp = () => {
    drawing.current = false;
  };
  const saveRoi = async () => {
    if (!selected || !draft) return;
    const x0 = Math.min(draft.x0, draft.x1);
    const y0 = Math.min(draft.y0, draft.y1);
    const x1 = Math.max(draft.x0, draft.x1);
    const y1 = Math.max(draft.y0, draft.y1);
    try {
      await api.saveRoi(selected.course, selected.lecture, {
        id: roiId,
        label: roiId,
        polygon: [[x0, y0], [x1, y0], [x1, y1], [x0, y1]],
      });
      setRois((await api.rois(selected.course, selected.lecture)).rois);
      setDraft(null);
    } catch (e) {
      setError(String(e));
    }
  };

  const statusOf = (stage: string): string => {
    if (!detail) return "pending";
    if (stage === "acq") {
      const streams = detail.manifest.streams;
      return streams.length > 0 && streams.every((s) => s.status === "complete")
        ? "complete"
        : "pending";
    }
    if (stage === "slides" && !detail.manifest.streams.some((s) => s.role === "ppt")) {
      return "skipped";
    }
    if (stage === "board" && !detail.manifest.streams.some((s) => s.role === "teacher")) {
      return "skipped";
    }
    return detail.manifest.stages[stage]?.status ?? "pending";
  };

  // Build 不重复跑已完成的 ASR/PPT/板书；时间轴、教案、渲染每次重建。
  const buildStages = (skips: Set<string> = buildSkips): string[] => {
    const stages: string[] = [];
    const streams = detail?.manifest.streams ?? [];
    const hasTeacher = streams.some(
      (s) => s.role === "teacher" && s.status === "complete"
    );
    const asrStatus = statusOf("asr");
    if (
      !skips.has("asr") &&
      backend &&
      asrStatus !== "complete" &&
      asrStatus !== "skipped"
    ) {
      stages.push("asr");
    }
    const slidesStatus = statusOf("slides");
    if (slidesStatus !== "complete" && slidesStatus !== "skipped") {
      stages.push("slides");
    }
    if (
      !skips.has("board") &&
      hasTeacher &&
      statusOf("board") !== "complete"
    ) {
      stages.push("board");
    }
    if (
      !skips.has("repair") &&
      (stages.includes("board") || statusOf("board") === "complete") &&
      statusOf("repair") !== "complete"
    ) {
      stages.push("repair");
    }
    stages.push("timeline");
    if (!skips.has("material")) {
      stages.push("material", "render");
    }
    return stages;
  };

  const groups = useMemo(() => {
    const map: Record<string, FileItem[]> = {};
    for (const file of files) {
      const name = groupOf(file.path);
      (map[name] ||= []).push(file);
    }
    return ARTIFACT_ORDER.filter((name) => map[name]?.length).map((name) => ({
      name,
      items: map[name],
    }));
  }, [files]);

  const libraryCourses = useMemo(() => {
    const map = new Map<
      string,
      { course: string; title: string; lectures: LectureSummary[] }
    >();
    for (const item of allLectures) {
      const group = map.get(item.course) || {
        course: item.course,
        title: item.course_title || item.course,
        lectures: [],
      };
      group.title = item.course_title || group.title;
      group.lectures.push(item);
      map.set(item.course, group);
    }
    return [...map.values()].sort((a, b) =>
      a.title.localeCompare(b.title, "zh-CN")
    );
  }, [allLectures]);

  const materialUrl =
    selected && files.some((f) => f.path === "material/index.html")
      ? api.pkgUrl(selected.course, selected.lecture, "material/index.html")
      : "";

  const renderStageDetail = () => {
    if (!detail) return null;
    const record = detail.manifest.stages[activeStage];
    let body: ReactNode = null;

    if (activeStage === "acq") {
      body = (
        <>
          <p className="muted">原始资源由 SPOC 导入或本地导入写入，后续步骤只读。</p>
          <table>
            <thead><tr><th>流</th><th>状态</th><th>大小</th><th>路径</th></tr></thead>
            <tbody>
              {detail.manifest.streams.map((s) => (
                <tr key={s.role}>
                  <td>{s.role}</td>
                  <td><Badge status={s.status} /></td>
                  <td>{fmtSize(s.size)}</td>
                  <td>{s.path}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="row" style={{ marginTop: "0.75rem" }}>
            <button onClick={() => setShowNew(true)}>导入另一讲</button>
            <button onClick={() => void deleteLecture()}>删除讲次</button>
          </div>
        </>
      );
    } else if (activeStage === "asr") {
      body = (
        <>
          <div className="row">
            <label>后端</label>
            <select value={backend} onChange={(e) => setBackend(e.target.value)}>
              <option value="">（跳过）</option>
              <option value="faster-whisper">faster-whisper（本地）</option>
              <option value="funasr">funasr（本地）</option>
              <option value="stub">stub（测试）</option>
            </select>
            {backend === "stub" && (
              <input
                placeholder="stub JSON 路径"
                value={stubJson}
                onChange={(e) => setStubJson(e.target.value)}
                style={{ width: "18rem" }}
              />
            )}
            <button className="primary" onClick={() => void startRun(["asr"])}>
              运行语音识别
            </button>
          </div>
          <p className="muted">
            使用 data/asr.config.json 的模型与设备设置；有 GPU 用 GPU，失败自动回退 CPU。
          </p>
        </>
      );
    } else if (activeStage === "slides") {
      body = (
        <div className="row">
          <label>采样 FPS</label>
          <input type="number" min={0.2} step={0.2} value={fps}
            onChange={(e) => setFps(Number(e.target.value))} style={{ width: "5rem" }} />
          <button className="primary" onClick={() => void startRun(["slides"])}>运行 PPT 提取</button>
        </div>
      );
    } else if (activeStage === "board") {
      body = (
        <>
          <div className="row">
            <label>时间（秒）</label>
            <input type="number" min={0} value={frameTime}
              onChange={(e) => setFrameTime(Number(e.target.value))} style={{ width: "7rem" }} />
            <label>ROI ID</label>
            <input value={roiId} onChange={(e) => setRoiId(e.target.value)} style={{ width: "7rem" }} />
            <button onClick={() => void saveRoi()} disabled={!draft}>保存当前框选</button>
            <button className="primary" onClick={() => void startRun(["board"])}>运行板书提取</button>
          </div>
          <p className="muted">在图像上拖拽画框；坐标为归一化值。</p>
          {record?.status === "skipped" && record.error && (
            <p className="error">{record.error}</p>
          )}
          <div
            className="roi-stage"
            onMouseDown={onDown}
            onMouseMove={onMove}
            onMouseUp={onUp}
            onMouseLeave={onUp}
          >
            <img
              src={api.frameUrl(selected!.course, selected!.lecture, "teacher", frameTime)}
              alt="教师流帧"
              draggable={false}
            />
            {draft && (
              <div className="roi-box" style={{
                left: `${Math.min(draft.x0, draft.x1) * 100}%`,
                top: `${Math.min(draft.y0, draft.y1) * 100}%`,
                width: `${Math.abs(draft.x1 - draft.x0) * 100}%`,
                height: `${Math.abs(draft.y1 - draft.y0) * 100}%`,
              }} />
            )}
          </div>
          <table style={{ marginTop: "0.75rem" }}>
            <thead><tr><th>ID</th><th>标签</th><th>多边形</th></tr></thead>
            <tbody>
              {rois.map((roi) => (
                <tr key={roi.id}>
                  <td>{roi.id}</td>
                  <td>{roi.label}</td>
                  <td className="muted">{JSON.stringify(roi.polygon)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      );
    } else if (activeStage === "timeline") {
      body = (
        <div className="row">
          <label>分段秒数</label>
          <input type="number" min={30} step={30} value={segmentSeconds}
            onChange={(e) => setSegmentSeconds(Number(e.target.value))} style={{ width: "6rem" }} />
          <button className="primary" onClick={() => void startRun(["timeline"])}>运行时间轴</button>
        </div>
      );
    } else if (activeStage === "material") {
      body = (
        <>
          {config ? (
            <>
              <div className="row">
                <label>Base URL</label>
                <input value={config.base_url} style={{ width: "18rem" }}
                  onChange={(e) => setConfig({ ...config, base_url: e.target.value })} />
              </div>
              <div className="row" style={{ marginTop: "0.5rem" }}>
                <label>Model</label>
                <input value={config.model} style={{ width: "12rem" }}
                  onChange={(e) => setConfig({ ...config, model: e.target.value })} />
              </div>
              <div className="row" style={{ marginTop: "0.5rem" }}>
                <label>API Key</label>
                <input type="password" placeholder={config.has_key ? "已保存（留空不改）" : "未设置"}
                  value={apiKey} onChange={(e) => setApiKey(e.target.value)} style={{ width: "22rem" }} />
                <button onClick={() => void saveConfig()}>保存</button>
              </div>
              <div className="row" style={{ marginTop: "0.5rem" }}>
                <label style={{ display: "flex", alignItems: "center", gap: "0.4rem" }}>
                  <input type="checkbox" checked={chapterized}
                    onChange={(e) => setChapterized(e.target.checked)} />
                  章节化讲解（推荐）
                </label>
                <span className="muted">按章节组织，使用 deepseek-chat</span>
              </div>
              <div className="row" style={{ marginTop: "0.5rem" }}>
                <label>最多分段</label>
                <input type="number" min={0} value={maxSegments ?? 0} disabled={chapterized}
                  onChange={(e) => setMaxSegments(Number(e.target.value) || null)} style={{ width: "6rem" }} />
                <button className="primary" onClick={() => void startRun(["material"])}>生成教案</button>
              </div>
              <div className="row" style={{ marginTop: "0.75rem" }}>
                <label>存储位置</label>
                <input
                  value={storageRoot}
                  onChange={(e) => setStorageRoot(e.target.value)}
                  style={{ width: "30rem" }}
                  placeholder="D:\BuaaRecData"
                />
                <button onClick={() => void saveStorage()}>保存存储位置</button>
                {storageMessage && <span className="muted">{storageMessage}</span>}
              </div>
              <p className="muted">
                重启 Studio 后生效；也可用 --root 或环境变量 BUAA_REC_ROOT 覆盖。
              </p>
              {!config.has_key && <p className="muted">未配置 API Key 时 material 阶段会被跳过。</p>}
            </>
          ) : (
            <p className="muted">加载配置…</p>
          )}
        </>
      );
    } else if (activeStage === "render") {
      body = (
        <div className="row">
          <button className="primary" onClick={() => void startRun(["render"])}>渲染 HTML</button>
          {materialUrl && (
            <a href={materialUrl} target="_blank" rel="noreferrer">打开教案</a>
          )}
        </div>
      );
    }

    return (
      <>
        <div className="row" style={{ marginBottom: "0.6rem" }}>
          <Badge status={statusOf(activeStage)} />
          {record?.updated_at && <span className="muted">{record.updated_at}</span>}
          {record?.error && <span className="error">{record.error}</span>}
        </div>
        {body}
      </>
    );
  };

  return (
    <div className="app">
      <main className="main">
        {error && <div className="panel error">{error}</div>}
        {versionWarning && (
          <div className="panel error">{versionWarning}</div>
        )}
        {task?.status === "failed" && (
          <div className="panel error">任务失败：{task.error || "未知错误"}</div>
        )}
        {task?.status === "running" && (
          <div className="panel">
            <div className="row">
              <strong>处理中</strong>
              <span className="muted">{stageLabel(task.progress?.stage)}</span>
              <span className="muted">{task.progress?.detail || ""}</span>
            </div>
            <div className={`progress${task.progress?.percent == null ? " indeterminate" : ""}`}>
              <div style={{ width: `${task.progress?.percent ?? 0}%` }} />
            </div>
          </div>
        )}

        {showNew && (
          <div className="panel">
            <h2>导入课程</h2>
            <p className="muted">全部课程已统一从「全部课程」进入；这里用于本地文件导入。</p>
            {importMode === "spoc" && (
              <>
                <p className="muted">
                  {spocInfo?.configured
                    ? `会话已配置：${spocInfo.headers.join(", ") || "仅 Cookie"}`
                    : "未登录。下面两种方式任选其一。"}
                </p>
                <h3 style={{ fontSize: "0.95rem", margin: "0.5rem 0" }}>学期课程</h3>
                <div className="row">
                  <label>学期</label>
                  <select
                    value={semester}
                    onChange={(e) => setSemester(e.target.value)}
                    disabled={semesters.length === 0}
                  >
                    {semesters.map((item) => (
                      <option key={item.xnxq} value={item.xnxq}>
                        {item.name}{item.current ? "（当前）" : ""}
                      </option>
                    ))}
                  </select>
                  <span className="muted">{semesterCourses.length} 门</span>
                </div>
                {semesterError && <p className="error">{semesterError}</p>}
                <div className="artifact-grid">
                  {semesterCourses.map((course) => (
                    <button
                      key={course.kcid}
                      className={spocCourseTitle === course.title ? "primary" : ""}
                      onClick={() => void openSpocCourse(course)}
                    >
                      <strong>{course.title}</strong>
                      <div className="muted">
                        {course.code}
                        {course.teacher ? ` · ${course.teacher}` : ""}
                      </div>
                      {!course.classroom_id && (
                        <div className="muted">点击解析课堂录像</div>
                      )}
                    </button>
                  ))}
                </div>
                {semesterCourses.length === 0 && !semesterError && (
                  <p className="muted">
                    {spocInfo?.configured
                      ? "当前学期没有课程。"
                      : "登录后自动加载学期课程。"}
                  </p>
                )}
                <h3 style={{ fontSize: "0.95rem", margin: "0.75rem 0 0.5rem" }}>账号密码登录</h3>
                <p className="muted">密码只用于本次登录，不会保存。验证码/二次验证时请改用方式二。</p>
                <div className="row">
                  <label>学号</label>
                  <input value={spocUser} onChange={(e) => setSpocUser(e.target.value)} style={{ width: "12rem" }} />
                  <label>密码</label>
                  <input type="password" value={spocPassword}
                    onChange={(e) => setSpocPassword(e.target.value)} style={{ width: "12rem" }} />
                  <button className="primary" onClick={() => void loginSpoc()}
                    disabled={!spocUser.trim() || !spocPassword}>登录</button>
                </div>
                <h3 style={{ fontSize: "0.95rem", margin: "0.75rem 0 0.5rem" }}>方式二：粘贴 cURL</h3>
                <p className="muted">DevTools → Network → 右键 catalogue 请求 → Copy → Copy as cURL。</p>
                <div className="row">
                  <textarea rows={4} placeholder="curl 'https://classroom.msa.buaa.edu.cn/...' -H 'cookie: ...' ..."
                    value={spocCurl} onChange={(e) => setSpocCurl(e.target.value)} />
                </div>
                <div className="row">
                  <button className="primary" onClick={() => void importSpocCurl()}
                    disabled={!spocCurl.trim()}>从 cURL 导入会话</button>
                </div>
                <details style={{ marginTop: "0.5rem" }}>
                  <summary className="muted">或手动填写 Cookie / Headers</summary>
                  <div className="row" style={{ marginTop: "0.5rem" }}>
                    <label>Cookie</label>
                    <textarea rows={3} placeholder="name=value; name2=value2"
                      value={spocCookie} onChange={(e) => setSpocCookie(e.target.value)} />
                  </div>
                  <div className="row" style={{ marginTop: "0.5rem" }}>
                    <label>username</label>
                    <input value={spocUser} onChange={(e) => setSpocUser(e.target.value)} style={{ width: "12rem" }} />
                    <label>tenant-id</label>
                    <input value={spocTenant} onChange={(e) => setSpocTenant(e.target.value)} style={{ width: "12rem" }} />
                    <button onClick={() => void saveSpoc()}>保存会话</button>
                  </div>
                </details>
                <details style={{ marginTop: "0.75rem" }}>
                  <summary className="muted">手动输入课程 ID / 课堂页 URL</summary>
                  <div className="row" style={{ marginTop: "0.5rem" }}>
                    <input value={spocCourse} onChange={(e) => setSpocCourse(e.target.value)} style={{ width: "22rem" }} />
                    <button onClick={() => void loadSpoc()} disabled={!spocCourse.trim()}>加载讲次</button>
                  </div>
                </details>
                {spocMessage && <p className="muted">{spocMessage}</p>}
                {spocCourseTitle && (
                  <p className="muted">当前课程：{spocCourseTitle}</p>
                )}
                <table style={{ marginTop: "0.75rem" }}>
                  <thead><tr><th>讲次 ID</th><th>日期</th><th>标题</th><th>类型</th><th></th></tr></thead>
                  <tbody>
                    {spocList.map((item) => (
                      <tr key={item.sub_id}>
                        <td>{item.sub_id}</td>
                        <td>{formatStart(item.start_at)}</td>
                        <td>{item.title}</td>
                        <td>{item.has_recording ? "录播" : "未录制"}</td>
                        <td>
                          <button className="primary" onClick={() => void importSpoc(item)}
                            disabled={!item.has_recording}>
                            {item.has_recording ? "导入" : "无录播"}
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                <div className="row" style={{ marginTop: "0.75rem" }}>
                  <button onClick={() => setShowNew(false)}>取消</button>
                </div>
              </>
            )}
            {importMode === "local" && (
              <>
                <div className="row">
                  <label>课程 ID</label>
                  <input value={newCourse} onChange={(e) => setNewCourse(e.target.value)} style={{ width: "10rem" }} />
                  <label>课程名称</label>
                  <input value={newCourseTitle} onChange={(e) => setNewCourseTitle(e.target.value)} style={{ width: "14rem" }} />
                </div>
                <div className="row" style={{ marginTop: "0.5rem" }}>
                  <label>讲次 ID</label>
                  <input value={newLecture} onChange={(e) => setNewLecture(e.target.value)} style={{ width: "10rem" }} />
                  <label>讲次标题</label>
                  <input value={newTitle} onChange={(e) => setNewTitle(e.target.value)} style={{ width: "14rem" }} />
                </div>
                <div className="row" style={{ marginTop: "0.5rem" }}>
                  <label>教师流</label>
                  <input type="file" accept="video/*" onChange={(e) => setTeacherFile(e.target.files?.[0] ?? null)} />
                  <label>PPT 流</label>
                  <input type="file" accept="video/*" onChange={(e) => setPptFile(e.target.files?.[0] ?? null)} />
                </div>
                <div className="row" style={{ marginTop: "0.75rem" }}>
                  <button className="primary" onClick={() => void createLecture()} disabled={!newCourse || !newLecture}>创建</button>
                  <button onClick={() => setShowNew(false)}>取消</button>
                </div>
              </>
            )}
          </div>
        )}

        {!selected && !showNew && (
          <div className="library">
            <div className="library-head">
              <div>
                <h2>书架</h2>
                <p className="muted">
                  已生成的教案直接阅读；需要新讲次时从这里开始构建。
                </p>
              </div>
              <div className="row">
                <button className="primary" onClick={() => setCatalogOpen(true)}>
                  全部课程
                </button>
              </div>
            </div>
            {allLectures.length === 0 ? (
              <div className="panel">
                还没有学习材料。点击「全部课程」选择讲次开始。
              </div>
            ) : (
              <div className="library-course-list">
                {libraryCourses.map((group) => {
                  const open =
                    expandedCourse === group.course || libraryCourses.length === 1;
                  const completed = group.lectures.filter(
                    (item) => item.stages.render === "complete"
                  );
                  const doneCount = completed.length;
                  return (
                    <div className="library-course-group" key={group.course}>
                      <div className="library-course-head">
                        <button
                          className="library-course-toggle"
                          onClick={() =>
                            setExpandedCourse(open ? null : group.course)
                          }
                        >
                          <div>
                            <strong>{group.title}</strong>
                            <span className="muted">
                              {group.lectures.length} 讲 · 已完成 {doneCount} 讲
                            </span>
                          </div>
                          <span className="muted">{open ? "收起" : "查看讲次"}</span>
                        </button>
                      </div>
                      {open && (
                        <div className="library-grid library-course-lectures">
                          {group.lectures.map((item) => {
                            const hasMaterial = item.stages.render === "complete";
                            return (
                              <div
                                className="library-card"
                                key={`${item.course}/${item.lecture}`}
                              >
                                <div className="library-course">
                                  {item.title || item.lecture}
                                </div>
                                <div className="muted">{item.lecture}</div>
                                <div className="row library-actions">
                                  <Badge status={hasMaterial ? "complete" : "pending"} />
                                  {hasMaterial && (
                                    <button
                                      onClick={() =>
                                        window.open(
                                          api.pkgUrl(
                                            item.course,
                                            item.lecture,
                                            "material/index.html"
                                          ),
                                          "_blank",
                                          "noopener,noreferrer"
                                        )
                                      }
                                      title="只打开教案 HTML"
                                    >
                                      打开教案
                                    </button>
                                  )}
                                  <button
                                    className={hasMaterial ? "" : "primary"}
                                    onClick={() => {
                                      setSelected({
                                        course: item.course,
                                        lecture: item.lecture,
                                      });
                                      setTab("artifacts");
                                      setShowMaterial(false);
                                    }}
                                    title="进入课程产物界面"
                                  >
                                    进入课程
                                  </button>
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </div>
        )}

        {selected && detail && (
          <>
            <div className="row" style={{ marginBottom: "0.5rem", justifyContent: "space-between" }}>
              <div>
                <h2 style={{ margin: 0, fontSize: "1.15rem" }}>
                  {detail.meta.course.title || detail.meta.course.id} —{" "}
                  {detail.meta.lecture.title || detail.meta.lecture.id}
                </h2>
                <span className="muted">
                  {detail.meta.course.id} / {detail.meta.lecture.id}
                </span>
              </div>
              <div className="row">
                <button
                  onClick={() => {
                    setSelected(null);
                    setDetail(null);
                    setShowNew(false);
                    setTab("work");
                  }}
                >
                  ← 书架
                </button>
                <button
                  onClick={() => {
                    window.location.href = api.exportGroup(
                      selected.course,
                      selected.lecture,
                      "pack"
                    );
                  }}
                  title="导出 slides、board、transcript、material 和报告（不含原视频）"
                >
                  导出 Pack
                </button>
                <button
                  onClick={() => {
                    window.location.href = api.exportGroup(
                      selected.course,
                      selected.lecture,
                      "report"
                    );
                  }}
                >
                  导出报告
                </button>
                <button onClick={() => void deleteLecture()}>删除讲次</button>
              </div>
            </div>
            <div className="tabs">
              <button className={tab === "work" ? "active" : ""} onClick={() => setTab("work")}>工作</button>
              <button className={tab === "artifacts" ? "active" : ""} onClick={() => setTab("artifacts")}>产物</button>
            </div>

            {tab === "work" && (
              <>
                <div className="panel">
                  <div className="flow">
                    {FLOW.map((node, index) => (
                      <Fragment key={node.id}>
                        <button
                          className={`flow-node status-${statusOf(node.id)}${activeStage === node.id ? " active" : ""}`}
                          onClick={() => setActiveStage(node.id)}
                        >
                          <span className="flow-step">第 {index + 1} 步</span>
                          <strong>{node.label}</strong>
                          <span className="muted">{node.desc}</span>
                          <Badge status={statusOf(node.id)} />
                        </button>
                        {index < FLOW.length - 1 && <span className="flow-arrow">→</span>}
                      </Fragment>
                    ))}
                  </div>
                  <div className="build-bar">
                    <div>
                      <strong>Build</strong>
                      <div className="muted">
                        先在各节点调整参数，然后一键执行：语音识别 → PPT/板书 → 时间轴 → 教案 → HTML
                      </div>
                      <div className="muted build-summary">
                        ASR：{backend || "asr.config.json"} · 分段 {segmentSeconds}s ·
                        教案：{chapterized ? "章节化" : "分段"} · API Key：
                        {config?.has_key ? "已配置" : "未配置"}
                      </div>
                    </div>
                    <div className="row">
                      <button
                        className="primary build-btn"
                        onClick={requestBuild}
                        disabled={task?.status === "running"}
                      >
                        {task?.status === "running" ? "构建中…" : "一键 Build"}
                      </button>
                      {task?.status === "running" && taskId && (
                        <button onClick={() => void api.cancel(taskId)}>取消</button>
                      )}
                    </div>
                  </div>
                </div>

                <div className="panel">
                  <h2>{stageLabel(activeStage)} · 设置</h2>
                  {renderStageDetail()}
                </div>
              </>
            )}

            {tab === "artifacts" && (
              <>
                {groups.length === 0 && <div className="panel">还没有产物。</div>}
                {groups.map((group) => {
                  const showAll = expandedGroups[group.name] === true;
                  const items = showAll ? group.items : group.items.slice(0, 12);
                  const exportKind =
                    group.name === "PPT"
                      ? "slides"
                      : group.name === "板书"
                        ? "board"
                        : null;
                  return (
                    <div className="panel" key={group.name}>
                      <div className="row">
                        <h2>{group.name}（{group.items.length}）</h2>
                        {exportKind && selected && (
                          <button
                            onClick={() => {
                              window.location.href = api.exportGroup(
                                selected.course,
                                selected.lecture,
                                exportKind
                              );
                            }}
                            title={`导出全部 ${group.name} 为 ZIP`}
                          >
                            一键导出
                          </button>
                        )}
                        {group.items.length > 12 && (
                          <button
                            onClick={() =>
                              setExpandedGroups((prev) => ({
                                ...prev,
                                [group.name]: !showAll,
                              }))
                            }
                          >
                            {showAll ? "收起" : `显示全部 ${group.items.length} 项`}
                          </button>
                        )}
                      </div>
                      <div className="artifact-grid">
                        {items.map((file) => (
                          <div className="artifact-card" key={file.path}>
                            {isImage(file.path) && (
                              <img src={file.url} alt={file.path} loading="lazy" />
                            )}
                            <a href={file.url} target="_blank" rel="noreferrer">
                              {file.path.split("/").pop()}
                            </a>
                            <div className="muted">{fmtSize(file.size)}</div>
                          </div>
                        ))}
                      </div>
                    </div>
                  );
                })}
                {materialUrl && (
                  <div className="panel">
                    <div className="row">
                      <h2>教案预览</h2>
                      {selected && (
                        <button
                          onClick={() => {
                            window.location.href = api.exportGroup(
                              selected.course,
                              selected.lecture,
                              "material"
                            );
                          }}
                          title="导出单文件 HTML（内联样式、脚本和图片）"
                        >
                          导出 HTML
                        </button>
                      )}
                    </div>
                    <button className="primary" onClick={() => setShowMaterial((v) => !v)}>
                      {showMaterial ? "收起教案" : "打开教案"}
                    </button>
                    {showMaterial && (
                      <iframe className="material-frame" src={materialUrl} title="教案" style={{ marginTop: "0.75rem" }} />
                    )}
                  </div>
                )}
              </>
            )}
          </>
        )}
      </main>

      {catalogOpen && (
        <CatalogBrowser
          onClose={() => setCatalogOpen(false)}
          onProcessed={(course, lecture) => {
            setCatalogOpen(false);
            setSelected({ course, lecture });
            setTab("work");
            void refreshCourses();
            void refreshLibrary();
          }}
        />
      )}

      {preflight && (
        <div
          className="modal-backdrop"
          onClick={(event) => {
            if (event.target === event.currentTarget) {
              setPreflight(null);
              setBuildSkips(new Set());
            }
          }}
        >
          <div className="modal">
            <div className="modal-head">
              <h2>构建前检查</h2>
              <button
                onClick={() => {
                  setPreflight(null);
                  setBuildSkips(new Set());
                }}
              >
                ×
              </button>
            </div>
            <p className="muted">
              以下项目还没配置。你可以先去设置，或对本次构建显式跳过。
            </p>
            {preflight.map((issue) => {
              const skipped = buildSkips.has(issue.skipKey);
              return (
                <div className="preflight-item" key={issue.skipKey}>
                  <div>
                    <strong>{issue.title}</strong>
                    <div className="muted">{issue.detail}</div>
                  </div>
                  <div className="row">
                    <button
                      onClick={() => {
                        setPreflight(null);
                        setBuildSkips(new Set());
                        setActiveStage(issue.stage);
                        setTab("work");
                      }}
                    >
                      去设置
                    </button>
                    <button
                      className={skipped ? "primary" : ""}
                      onClick={() => toggleBuildSkip(issue)}
                    >
                      {skipped ? "已跳过" : "跳过此项"}
                    </button>
                  </div>
                </div>
              );
            })}
            <div className="modal-actions">
              <button
                onClick={() => {
                  setPreflight(null);
                  setBuildSkips(new Set());
                }}
              >
                取消
              </button>
              <button
                className="primary"
                disabled={!preflight.every((issue) =>
                  buildSkips.has(issue.skipKey)
                )}
                onClick={() => {
                  const skips = buildSkips;
                  setPreflight(null);
                  void startRun(buildStages(skips));
                }}
              >
                按当前选择开始
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
