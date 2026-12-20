import { useEffect, useMemo, useRef, useState } from "react";
import type { MouseEvent } from "react";
import { api } from "./api";
import type {
  AppConfig,
  SpocCourse,
  SpocLecture,
  SpocSemester,
  SpocSession,
  TaskStatus,
} from "./types";

type Step = 1 | 2 | 3 | 4 | 5;
type Phase = "idle" | "process" | "paused" | "done" | "failed";
type Box = { x0: number; y0: number; x1: number; y1: number };

type Props = {
  config: AppConfig | null;
  backend: string;
  fps: number;
  segmentSeconds: number;
  chapterized: boolean;
  onClose: () => void;
  onComplete: (course: string, lecture: string) => void;
};

const STEP_LABELS = ["登录", "选课程", "参数", "确认", "构建"];
const STAGE_LABELS: Record<string, string> = {
  acq: "下载资源",
  asr: "语音识别",
  slides: "PPT 提取",
  board: "板书提取",
  repair: "转录修复",
  timeline: "时间轴",
  material: "生成教案",
  render: "渲染 HTML",
};

function polygonOf(box: Box): number[][] {
  const left = Math.min(box.x0, box.x1);
  const right = Math.max(box.x0, box.x1);
  const top = Math.min(box.y0, box.y1);
  const bottom = Math.max(box.y0, box.y1);
  return [
    [left, top],
    [right, top],
    [right, bottom],
    [left, bottom],
  ];
}

export default function GuidedBuild({
  config,
  backend,
  fps,
  segmentSeconds,
  chapterized,
  onClose,
  onComplete,
}: Props) {
  const [step, setStep] = useState<Step>(1);
  const [session, setSession] = useState<SpocSession | null>(null);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [curl, setCurl] = useState("");
  const [loginBusy, setLoginBusy] = useState(false);

  const [semesters, setSemesters] = useState<SpocSemester[]>([]);
  const [semester, setSemester] = useState("");
  const [courses, setCourses] = useState<SpocCourse[]>([]);
  const [course, setCourse] = useState<SpocCourse | null>(null);
  const [classroomId, setClassroomId] = useState("");
  const [lectures, setLectures] = useState<SpocLecture[]>([]);
  const [lecture, setLecture] = useState<SpocLecture | null>(null);
  const [coursesBusy, setCoursesBusy] = useState(false);
  const [courseError, setCourseError] = useState("");
  const [semesterReload, setSemesterReload] = useState(0);

  const [roiBox, setRoiBox] = useState<Box | null>(null);
  const [draft, setDraft] = useState<Box | null>(null);
  const [skipBoard, setSkipBoard] = useState(false);
  const [apiKey, setApiKey] = useState("");
  const [savingKey, setSavingKey] = useState(false);
  const [keySaved, setKeySaved] = useState(false);

  const [phase, setPhase] = useState<Phase>("idle");
  const [taskId, setTaskId] = useState("");
  const [task, setTask] = useState<TaskStatus | null>(null);
  const [error, setError] = useState("");
  const previewRef = useRef<HTMLDivElement | null>(null);
  const drawing = useRef(false);

  useEffect(() => {
    void api
      .spocSession()
      .then(setSession)
      .catch(() => setSession(null));
  }, []);

  useEffect(() => {
    if (step !== 2 || !session?.configured) return;
    let active = true;
    void api
      .spocSemesters()
      .then((list) => {
        if (!active) return;
        setSemesters(list);
        setSemester(list.find((item) => item.current)?.xnxq ?? list[0]?.xnxq ?? "");
      })
      .catch((e) => active && setCourseError(String(e)));
    return () => {
      active = false;
    };
  }, [step, session?.configured, semesterReload]);

  useEffect(() => {
    if (!semester) {
      setCourses([]);
      return;
    }
    let active = true;
    setCoursesBusy(true);
    setCourseError("");
    void api
      .spocCourses(semester)
      .then((list) => active && setCourses(list))
      .catch((e) => active && setCourseError(String(e)))
      .finally(() => active && setCoursesBusy(false));
    return () => {
      active = false;
    };
  }, [semester]);

  useEffect(() => {
    if (!taskId || task?.status !== "running") return;
    let active = true;
    const timer = window.setInterval(async () => {
      try {
        const next = await api.task(taskId);
        if (!active) return;
        setTask(next);
        if (next.status === "complete") {
          setPhase("done");
        } else if (next.status === "paused" || next.status === "pausing") {
          setPhase("paused");
        } else if (next.status === "failed" || next.status === "cancelled") {
          setPhase("failed");
        }
      } catch (e) {
        if (active) setError(String(e));
      }
    }, 1000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
    // 后端单任务驱动下载与处理；前端只轮询状态。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [taskId, task?.status, phase]);

  async function startBuild() {
    if (!course || !lecture || !classroomId) return;
    setError("");
    setTask(null);
    setPhase("process");
    setStep(5);
    try {
      const result = await api.spocBuild({
        course: classroomId,
        lecture: lecture.sub_id,
        title: lecture.title,
        course_title: course.title,
        roi: roiBox
          ? { id: "r1", label: "黑板", polygon: polygonOf(roiBox) }
          : null,
        backend: backend || null,
        fps,
        segment_seconds: segmentSeconds,
        chapterized,
        skip_board: skipBoard || !roiBox,
      });
      setTaskId(result.task_id);
      setTask({
        status: "running",
        progress: { stage: "acq", detail: "已提交到后端" },
      });
    } catch (e) {
      setError(String(e));
      setPhase("failed");
    }
  }

  async function login() {
    setLoginBusy(true);
    setError("");
    try {
      const result = await api.spocLogin({
        username: username.trim(),
        password,
      });
      setPassword("");
      setSession({
        configured: result.configured,
        cookie_count: 0,
        headers: result.headers,
        spoc_token: result.spoc_token,
      });
    } catch (e) {
      setError(String(e));
    } finally {
      setLoginBusy(false);
    }
  }

  async function importCurl() {
    setLoginBusy(true);
    setError("");
    try {
      await api.saveSpocSession({ curl });
      setSession(await api.spocSession());
      setCurl("");
    } catch (e) {
      setError(String(e));
    } finally {
      setLoginBusy(false);
    }
  }

  async function chooseCourse(next: SpocCourse) {
    setCourse(next);
    setLecture(null);
    setLectures([]);
    setClassroomId("");
    setCourseError("");
    try {
      const resolved = await api.spocResolve(next.kcid);
      if (!resolved.course_id) {
        setCourseError("该课程在课堂平台暂无录像");
        return;
      }
      setClassroomId(resolved.course_id);
      const list = await api.spocLectures(resolved.course_id);
      setLectures(list);
    } catch (e) {
      setCourseError(String(e));
    }
  }

  function onDown(event: MouseEvent<HTMLDivElement>) {
    const rect = previewRef.current?.getBoundingClientRect();
    if (!rect) return;
    drawing.current = true;
    const x = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width));
    const y = Math.min(1, Math.max(0, (event.clientY - rect.top) / rect.height));
    setDraft({ x0: x, y0: y, x1: x, y1: y });
  }

  function onMove(event: MouseEvent<HTMLDivElement>) {
    if (!drawing.current || !draft) return;
    const rect = previewRef.current?.getBoundingClientRect();
    if (!rect) return;
    const x = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width));
    const y = Math.min(1, Math.max(0, (event.clientY - rect.top) / rect.height));
    setDraft({ ...draft, x1: x, y1: y });
  }

  function onUp() {
    if (!drawing.current) return;
    drawing.current = false;
    if (
      draft &&
      Math.abs(draft.x1 - draft.x0) > 0.03 &&
      Math.abs(draft.y1 - draft.y0) > 0.03
    ) {
      setRoiBox(draft);
      setSkipBoard(false);
    }
    setDraft(null);
  }

  async function saveKey() {
    if (!config || !apiKey.trim()) return;
    setSavingKey(true);
    try {
      await api.saveConfig({
        base_url: config.base_url,
        model: config.model,
        api_key: apiKey.trim(),
      });
      setApiKey("");
      setKeySaved(true);
      setError("");
    } catch (e) {
      setError(String(e));
    } finally {
      setSavingKey(false);
    }
  }

  const canLeaveLogin = Boolean(session?.configured);
  const canChooseLecture = Boolean(course && classroomId && lecture);
  const hasKey = Boolean(config?.has_key || keySaved);
  const canConfirm = Boolean(
    course && lecture && classroomId && (roiBox || skipBoard)
  );

  const progressPercent = task?.progress?.percent ?? 0;
  const phaseLabel =
    phase === "done"
      ? "已完成"
      : phase === "failed"
        ? "失败"
        : phase === "paused"
          ? "已暂停"
          : STAGE_LABELS[task?.progress?.stage || ""] || "处理中";

  const courseOptions = useMemo(
    () => courses.filter((item) => item.title.trim()),
    [courses]
  );

  return (
    <div className="guided-overlay">
      <div className="guided">
        <header className="guided-head">
          <div>
            <strong>新建构建</strong>
            <span className="muted">从课程选择到生成学习材料</span>
          </div>
          <div className="guided-steps">
            {STEP_LABELS.map((label, index) => {
              const number = (index + 1) as Step;
              const state =
                number < step ? "done" : number === step ? "active" : "future";
              return (
                <div className={`guided-step ${state}`} key={label}>
                  <span>{number < step ? "✓" : number}</span>
                  {label}
                </div>
              );
            })}
          </div>
          <button className="guided-close" onClick={onClose} aria-label="关闭">
            ×
          </button>
        </header>

        <main className="guided-body">
          {error && <div className="panel error">{error}</div>}

          {step === 1 && (
            <div className="wizard-narrow">
              <h2>登录</h2>
              <p className="muted">
                登录只用于下载课程资源；已有教案无需登录即可阅读。密码只用于本次登录，不保存。
              </p>
              {session?.configured ? (
                <div className="success-card">
                  <strong>已登录</strong>
                  <span className="muted">可以直接继续，或重新导入会话。</span>
                  <button
                    onClick={() =>
                      setSession({
                        configured: false,
                        cookie_count: 0,
                        headers: [],
                      })
                    }
                  >
                    重新登录 / 更换会话
                  </button>
                </div>
              ) : (
                <>
                  <div className="form-card">
                    <label>学号</label>
                    <input
                      value={username}
                      onChange={(event) => setUsername(event.target.value)}
                      placeholder="学号"
                    />
                    <label>密码</label>
                    <input
                      type="password"
                      value={password}
                      onChange={(event) => setPassword(event.target.value)}
                      placeholder="密码"
                    />
                    <button
                      className="primary"
                      disabled={loginBusy || !username.trim() || !password}
                      onClick={() => void login()}
                    >
                      {loginBusy ? "登录中…" : "登录"}
                    </button>
                  </div>
                  <details className="form-card">
                    <summary>或粘贴 cURL / Cookie</summary>
                    <p className="muted">
                      DevTools → Network → 任意 SPOC 请求 → Copy as cURL。
                    </p>
                    <textarea
                      rows={4}
                      value={curl}
                      onChange={(event) => setCurl(event.target.value)}
                      placeholder="curl 'https://spoc.buaa.edu.cn/...' -H 'cookie: ...'"
                    />
                    <button
                      disabled={loginBusy || !curl.trim()}
                      onClick={() => void importCurl()}
                    >
                      导入会话
                    </button>
                  </details>
                </>
              )}
            </div>
          )}

          {step === 2 && (
            <div className="course-picker">
              <div className="picker-head">
                <h2>选择课程与讲次</h2>
                <select
                  value={semester}
                  onChange={(event) => setSemester(event.target.value)}
                >
                  {semesters.map((item) => (
                    <option value={item.xnxq} key={item.xnxq}>
                      {item.name}
                      {item.current ? "（当前）" : ""}
                    </option>
                  ))}
                </select>
              </div>
              {courseError && (
                <div className="row">
                  <p className="error">{courseError}</p>
                  <button
                    onClick={() => {
                      setCourseError("");
                      setSemester("");
                      setSemesterReload((value) => value + 1);
                    }}
                  >
                    重试
                  </button>
                </div>
              )}
              <div className="picker-grid">
                <div className="picker-column">
                  <div className="picker-label">课程</div>
                  {coursesBusy && <p className="muted">加载课程…</p>}
                  {courseOptions.map((item) => (
                    <button
                      key={item.kcid}
                      className={`picker-item ${course?.kcid === item.kcid ? "active" : ""}`}
                      onClick={() => void chooseCourse(item)}
                    >
                      <strong>{item.title}</strong>
                      <span className="muted">
                        {item.code}
                        {item.teacher ? ` · ${item.teacher}` : ""}
                      </span>
                    </button>
                  ))}
                </div>
                <div className="picker-column">
                  <div className="picker-label">讲次</div>
                  {!course && <p className="muted">先选择课程。</p>}
                  {course && !classroomId && !courseError && (
                    <p className="muted">正在解析课堂录像…</p>
                  )}
                  {lectures.map((item) => (
                    <button
                      key={item.sub_id}
                      className={`picker-item ${lecture?.sub_id === item.sub_id ? "active" : ""}`}
                      disabled={!item.has_recording}
                      onClick={() => setLecture(item)}
                    >
                      <strong>{item.title}</strong>
                      <span className="muted">
                        {item.has_recording ? "录播" : "未录制"}
                        {item.duration
                          ? ` · ${Math.round(item.duration / 60)} 分钟`
                          : ""}
                      </span>
                    </button>
                  ))}
                </div>
              </div>
            </div>
          )}

          {step === 3 && lecture && (
            <div className="param-grid">
              <div className="preview-card">
                <div className="picker-head">
                  <h2>预览与黑板 ROI</h2>
                  <span className="muted">在图上拖拽框选黑板区域</span>
                </div>
                {lecture.thumbnail ? (
                  <div
                    className="roi-preview"
                    ref={previewRef}
                    onMouseDown={onDown}
                    onMouseMove={onMove}
                    onMouseUp={onUp}
                    onMouseLeave={onUp}
                  >
                    <img src={lecture.thumbnail} alt="课程缩略图" draggable={false} />
                    {(draft || roiBox) && (
                      <div
                        className="roi-box"
                        style={{
                          left: `${Math.min((draft || roiBox)!.x0, (draft || roiBox)!.x1) * 100}%`,
                          top: `${Math.min((draft || roiBox)!.y0, (draft || roiBox)!.y1) * 100}%`,
                          width: `${Math.abs((draft || roiBox)!.x1 - (draft || roiBox)!.x0) * 100}%`,
                          height: `${Math.abs((draft || roiBox)!.y1 - (draft || roiBox)!.y0) * 100}%`,
                        }}
                      />
                    )}
                  </div>
                ) : (
                  <div className="preview-placeholder">
                    该讲次没有缩略图，可先跳过板书。
                  </div>
                )}
                <label className="check-row">
                  <input
                    type="checkbox"
                    checked={skipBoard}
                    onChange={(event) => {
                      setSkipBoard(event.target.checked);
                      if (event.target.checked) setRoiBox(null);
                    }}
                  />
                  本次跳过板书提取
                </label>
                <p className="muted">
                  ROI 会在下载完成后、板书提取开始前写入；未框选则必须显式跳过。
                </p>
              </div>

              <div className="settings-card">
                <h2>参数</h2>
                <div className="settings-block">
                  <strong>语音识别</strong>
                  <span className="muted">
                    使用 asr.config.json，GPU 优先，失败回退 CPU。
                  </span>
                </div>
                <div className="settings-block">
                  <strong>教案</strong>
                  <span className="muted">
                    {chapterized ? "章节化讲解" : "按段生成"}
                  </span>
                </div>
                <div className="settings-block">
                  <strong>模型 API Key</strong>
                  {hasKey ? (
                    <span className="muted">已配置</span>
                  ) : (
                    <div className="row">
                      <input
                        type="password"
                        value={apiKey}
                        onChange={(event) => setApiKey(event.target.value)}
                        placeholder="输入 API Key"
                      />
                      <button
                        disabled={savingKey || !apiKey.trim()}
                        onClick={() => void saveKey()}
                      >
                        {savingKey ? "保存中…" : "保存"}
                      </button>
                    </div>
                  )}
                </div>
                <div className="settings-block">
                  <strong>将执行</strong>
                  <span className="muted">
                    下载 → 语音 → {skipBoard ? "" : "板书 → "}时间轴 → 教案 → HTML
                  </span>
                </div>
              </div>
            </div>
          )}

          {step === 4 && course && lecture && (
            <div className="confirm-card">
              <h2>确认后开始构建</h2>
              <dl className="summary-list">
                <div><dt>课程</dt><dd>{course.title}</dd></div>
                <div><dt>讲次</dt><dd>{lecture.title}</dd></div>
                <div><dt>下载</dt><dd>教师流{lecture.thumbnail ? " + PPT/缩略图" : ""}</dd></div>
                <div><dt>板书</dt><dd>{roiBox ? "已框选 ROI" : "本次跳过"}</dd></div>
                <div><dt>教案</dt><dd>{chapterized ? "章节化讲解" : "按段生成"}</dd></div>
                <div><dt>API Key</dt><dd>{hasKey ? "已配置" : "未配置（教案会跳过）"}</dd></div>
              </dl>
              <p className="muted">
                只有按“开始构建”才开始下载；下载完成后会自动继续处理。
              </p>
              {!hasKey && (
                <p className="error">未配置 API Key，教案阶段会被跳过。</p>
              )}
              <button
                className="primary build-btn"
                disabled={!canConfirm}
                onClick={() => void startBuild()}
              >
                开始构建
              </button>
            </div>
          )}

          {step === 5 && (
            <div className="build-progress">
              <h2>{phaseLabel}</h2>
              <p className="muted">
                {task?.progress?.detail ||
                  (phase === "done" ? "学习材料已生成" : "准备中…")}
              </p>
              <div
                className={`progress${task?.progress?.percent == null ? " indeterminate" : ""}`}
              >
                <div style={{ width: `${progressPercent}%` }} />
              </div>
              <div className="build-meta">
                {course?.title} · {lecture?.title}
              </div>
              {phase === "done" && (
                <div className="success-card">
                  <strong>构建完成</strong>
                  <span className="muted">可以打开教案，或返回书架。</span>
                  <button
                    className="primary"
                    onClick={() => {
                      if (classroomId && lecture) {
                        onComplete(classroomId, lecture.sub_id);
                      }
                    }}
                  >
                    打开教案
                  </button>
                </div>
              )}
              {phase === "failed" && (
                <p className="error">{error || "构建失败，请查看任务日志。"}</p>
              )}
              {(task?.status === "running" ||
                task?.status === "pausing") && (
                <div className="row" style={{ marginTop: "0.8rem" }}>
                  <button onClick={() => void api.pauseTask(taskId)}>
                    暂停
                  </button>
                </div>
              )}
              {phase === "paused" && (
                <div className="row" style={{ marginTop: "0.8rem" }}>
                  <button className="primary" onClick={() => void startBuild()}>
                    继续
                  </button>
                </div>
              )}
            </div>
          )}
        </main>

        <footer className="guided-footer">
          <button
            disabled={step === 1 || step === 5}
            onClick={() => setStep((current) => Math.max(1, current - 1) as Step)}
          >
            上一步
          </button>
          <div className="muted">
            {step === 1 && !canLeaveLogin && "登录后才能选择课程"}
            {step === 2 && !canChooseLecture && "选择课程和讲次后继续"}
            {step === 3 && !canConfirm && "请框选 ROI，或勾选跳过板书"}
          </div>
          {step < 4 && (
            <button
              className="primary"
              disabled={
                (step === 1 && !canLeaveLogin) ||
                (step === 2 && !canChooseLecture) ||
                (step === 3 && !canConfirm)
              }
              onClick={() => setStep((current) => Math.min(5, current + 1) as Step)}
            >
              下一步
            </button>
          )}
          {step === 4 && (
            <button
              className="primary"
              disabled={!canConfirm}
              onClick={() => void startBuild()}
            >
              开始构建
            </button>
          )}
          {step === 5 && phase === "done" && (
            <button
              className="primary"
              onClick={() => {
                if (classroomId && lecture) onComplete(classroomId, lecture.sub_id);
              }}
            >
              完成
            </button>
          )}
        </footer>
      </div>
    </div>
  );
}
