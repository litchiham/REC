import { useEffect, useMemo, useRef, useState } from "react";
import type { PointerEvent } from "react";
import { api } from "./api";
import type { CatalogCourse, CatalogLecture, TaskStatus } from "./types";

type Props = {
  onClose: () => void;
  onProcessed?: (course: string, lecture: string) => void;
};

function fmtDuration(value: number | null | undefined): string {
  if (!value || !Number.isFinite(value)) return "—";
  const n = Math.round(value);
  const h = Math.floor(n / 3600);
  const m = Math.floor((n % 3600) / 60);
  const s = n % 60;
  return `${h ? `${h}:` : ""}${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

function parseTime(value: string): number | null {
  const text = value.trim();
  if (!text) return 0;
  if (/^\d+(\.\d+)?$/.test(text)) return Number(text);
  const parts = text.split(":").map(Number);
  if (parts.some((part) => !Number.isFinite(part))) return null;
  if (parts.length === 2) return parts[0] * 60 + parts[1];
  if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2];
  return null;
}

type RoiBox = { x0: number; y0: number; x1: number; y1: number };

function roiPolygon(box: RoiBox): number[][] {
  const x0 = Math.min(box.x0, box.x1);
  const x1 = Math.max(box.x0, box.x1);
  const y0 = Math.min(box.y0, box.y1);
  const y1 = Math.max(box.y0, box.y1);
  return [
    [x0, y0],
    [x1, y0],
    [x1, y1],
    [x0, y1],
  ];
}

function RoiThumb({
  src,
  box,
  onChange,
}: {
  src: string;
  box: RoiBox;
  onChange: (box: RoiBox) => void;
}) {
  const ref = useRef<HTMLDivElement | null>(null);
  const [dragStart, setDragStart] = useState<{ x: number; y: number } | null>(null);

  const point = (event: PointerEvent<HTMLDivElement>) => {
    const rect = ref.current?.getBoundingClientRect();
    if (!rect) return { x: 0, y: 0 };
    const clamp = (value: number) => Math.max(0, Math.min(1, value));
    return {
      x: clamp((event.clientX - rect.left) / rect.width),
      y: clamp((event.clientY - rect.top) / rect.height),
    };
  };

  const x0 = Math.min(box.x0, box.x1);
  const x1 = Math.max(box.x0, box.x1);
  const y0 = Math.min(box.y0, box.y1);
  const y1 = Math.max(box.y0, box.y1);

  return (
    <div
      className="roi-picker"
      ref={ref}
      onPointerDown={(event) => {
        event.preventDefault();
        const start = point(event);
        setDragStart(start);
        event.currentTarget.setPointerCapture(event.pointerId);
        onChange({ x0: start.x, y0: start.y, x1: start.x, y1: start.y });
      }}
      onPointerMove={(event) => {
        if (!dragStart) return;
        const current = point(event);
        onChange({
          x0: dragStart.x,
          y0: dragStart.y,
          x1: current.x,
          y1: current.y,
        });
      }}
      onPointerUp={() => setDragStart(null)}
      onPointerCancel={() => setDragStart(null)}
    >
      <img src={src} alt="教师画面" draggable={false} />
      <div
        className="roi-box"
        style={{
          left: `${x0 * 100}%`,
          top: `${y0 * 100}%`,
          width: `${(x1 - x0) * 100}%`,
          height: `${(y1 - y0) * 100}%`,
        }}
      />
    </div>
  );
}

export default function CatalogBrowser({ onClose, onProcessed }: Props) {
  const [query, setQuery] = useState("");
  const [courses, setCourses] = useState<CatalogCourse[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [selectedCourse, setSelectedCourse] = useState<CatalogCourse | null>(null);
  const [lectures, setLectures] = useState<CatalogLecture[]>([]);
  const [selectedLecture, setSelectedLecture] = useState<CatalogLecture | null>(null);
  const [loadingCourse, setLoadingCourse] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [refreshInfo, setRefreshInfo] = useState("");
  const [jumpText, setJumpText] = useState("0");
  const [frameKind, setFrameKind] = useState<"ppt" | "teacher">("ppt");
  const [frameUrl, setFrameUrl] = useState("");
  const [frameError, setFrameError] = useState("");
  const [frameLoading, setFrameLoading] = useState(false);
  const [taskId, setTaskId] = useState("");
  const [task, setTask] = useState<TaskStatus | null>(null);
  const [taskMode, setTaskMode] = useState<"process" | "capture">("process");
  const [processError, setProcessError] = useState("");
  const [batchSelected, setBatchSelected] = useState<Set<string>>(new Set());
  const [batchTaskId, setBatchTaskId] = useState("");
  const [batchTask, setBatchTask] = useState<TaskStatus | null>(null);
  const [batchError, setBatchError] = useState("");
  const [roiDialog, setRoiDialog] = useState<CatalogLecture[] | null>(null);
  const [roiBoxes, setRoiBoxes] = useState<Record<string, RoiBox>>({});
  const [roiTemplateBox, setRoiTemplateBox] = useState<RoiBox>({
    x0: 0,
    y0: 0,
    x1: 1,
    y1: 1,
  });
  const videoRef = useRef<HTMLVideoElement | null>(null);

  const search = async (offset = 0, append = false) => {
    setLoading(true);
    setError("");
    try {
      const data = await api.catalogCourses(query, 50, offset);
      setTotal(data.total);
      setCourses((prev) => (append ? [...prev, ...data.items] : data.items));
    } catch (err) {
      setError(String(err));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void search(0, false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (!taskId) return;
    let cancelled = false;
    const timer = window.setInterval(async () => {
      try {
        const next = await api.task(taskId);
        if (cancelled) return;
        setTask(next);
        if (next.status === "complete") {
          window.clearInterval(timer);
          if (selectedCourse && selectedLecture) {
            onProcessed?.(selectedCourse.course_id, selectedLecture.sub_id);
          }
        } else if (next.status === "failed" || next.status === "cancelled") {
          window.clearInterval(timer);
          setProcessError(next.error || next.progress?.detail || "处理失败");
        }
      } catch (err) {
        if (!cancelled) setProcessError(String(err));
      }
    }, 1000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [taskId, selectedCourse, selectedLecture, onProcessed]);

  useEffect(() => {
    if (!batchTaskId) return;
    let cancelled = false;
    const timer = window.setInterval(async () => {
      try {
        const next = await api.task(batchTaskId);
        if (cancelled) return;
        setBatchTask(next);
        if (["complete", "partial", "failed", "cancelled"].includes(next.status)) {
          window.clearInterval(timer);
        }
      } catch (err) {
        if (!cancelled) setBatchError(String(err));
      }
    }, 1000);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [batchTaskId]);

  const refreshLectures = async (course: CatalogCourse, silent = false) => {
    setRefreshing(true);
    if (!silent) setRefreshInfo("");
    try {
      const result = await api.catalogRefresh(course.course_id);
      if (result.lectures.length > 0) {
        setLectures(result.lectures);
      }
      setRefreshInfo(
        `已刷新：新增 ${result.stats.added} 讲，更新 ${result.stats.updated} 讲`
      );
    } catch (err) {
      if (!silent) setRefreshInfo(`刷新失败：${String(err)}`);
    } finally {
      setRefreshing(false);
    }
  };

  const openCourse = async (course: CatalogCourse) => {
    setSelectedCourse(course);
    setSelectedLecture(null);
    setLectures([]);
    setLoadingCourse(true);
    setError("");
    setFrameUrl("");
    setFrameError("");
    setRefreshInfo("");
    setBatchSelected(new Set());
    setBatchTask(null);
    setBatchTaskId("");
    setBatchError("");
    try {
      const data = await api.catalogCourse(course.course_id);
      setLectures(data.lectures);
      const first = data.lectures.find((item) => item.playback && item.url) || data.lectures[0];
      setSelectedLecture(first || null);
      void refreshLectures(course, true);
    } catch (err) {
      setError(String(err));
    } finally {
      setLoadingCourse(false);
    }
  };

  const selectLecture = (lecture: CatalogLecture) => {
    setSelectedLecture(lecture);
    setFrameUrl("");
    setFrameError("");
    setTaskId("");
    setTask(null);
    setProcessError("");
    setJumpText("0");
  };

  const jump = () => {
    const video = videoRef.current;
    if (!video) return;
    const seconds = parseTime(jumpText);
    if (seconds === null) {
      setFrameError("时间格式应为秒数、mm:ss 或 hh:mm:ss");
      return;
    }
    video.currentTime = Math.max(0, seconds);
    void video.play();
  };

  const captureFrame = async (kind: "ppt" | "teacher") => {
    if (!selectedCourse || !selectedLecture) return;
    setFrameLoading(true);
    setFrameError("");
    setFrameUrl("");
    try {
      const seconds = parseTime(jumpText);
      const t = seconds ?? videoRef.current?.currentTime ?? 0;
      const response = await fetch(
        api.catalogFrameUrl(selectedCourse.course_id, selectedLecture.sub_id, t, kind)
      );
      if (!response.ok) {
        const text = await response.text();
        let message = text;
        try {
          const data = JSON.parse(text) as { detail?: string };
          message = data.detail || text;
        } catch {
          // 保留原始错误
        }
        throw new Error(message || `HTTP ${response.status}`);
      }
      const blob = await response.blob();
      const next = URL.createObjectURL(blob);
      setFrameUrl((previous) => {
        if (previous) URL.revokeObjectURL(previous);
        return next;
      });
      setFrameKind(kind);
    } catch (err) {
      setFrameError(String(err));
    } finally {
      setFrameLoading(false);
    }
  };

  const processLecture = async () => {
    if (!selectedCourse || !selectedLecture) return;
    setProcessError("");
    setTask(null);
    setTaskId("");
    setTaskMode("process");
    try {
      const result = await api.spocBuild({
        course: selectedCourse.course_id,
        lecture: selectedLecture.sub_id,
        title: selectedLecture.title,
        course_title: selectedCourse.course_title,
      });
      setTaskId(result.task_id);
      setTask({ status: "running", progress: { status: "running", detail: "已提交处理任务" } });
    } catch (err) {
      setProcessError(String(err));
    }
  };

  const capturePpt = async () => {
    if (!selectedCourse || !selectedLecture) return;
    setProcessError("");
    setTask(null);
    setTaskId("");
    setTaskMode("capture");
    try {
      const result = await api.catalogCapturePpt({
        course_id: selectedCourse.course_id,
        sub_id: selectedLecture.sub_id,
        title: selectedLecture.title,
        course_title: selectedCourse.course_title,
      });
      setTaskId(result.task_id);
      setTask({
        status: "running",
        progress: { status: "running", detail: "已提交在线 PPT 截取任务" },
      });
    } catch (err) {
      setProcessError(String(err));
    }
  };

  const toggleBatch = (subId: string) => {
    setBatchSelected((previous) => {
      const next = new Set(previous);
      if (next.has(subId)) next.delete(subId);
      else next.add(subId);
      return next;
    });
  };

  const selectableLectures = useMemo(
    () => lectures.filter((item) => item.playback && item.url),
    [lectures]
  );

  const toggleAllBatch = () => {
    if (batchSelected.size >= selectableLectures.length) {
      setBatchSelected(new Set());
    } else {
      setBatchSelected(new Set(selectableLectures.map((item) => item.sub_id)));
    }
  };

  const openBatchRoi = () => {
    const selected = lectures.filter((item) => batchSelected.has(item.sub_id));
    if (selected.length === 0) return;
    const fallback: RoiBox = { x0: 0.0, y0: 0.0, x1: 1.0, y1: 1.0 };
    let template = fallback;
    try {
      const raw = localStorage.getItem(
        `roi-template:${selectedCourse?.course_id || ""}`
      );
      if (raw) {
        const parsed = JSON.parse(raw) as RoiBox;
        if (
          [parsed.x0, parsed.y0, parsed.x1, parsed.y1].every(
            (value) => typeof value === "number" && value >= 0 && value <= 1
          )
        ) {
          template = parsed;
        }
      }
    } catch {
      // 浏览器禁用 localStorage 时使用全画面
    }
    setRoiTemplateBox(template);
    setRoiBoxes(
      Object.fromEntries(selected.map((item) => [item.sub_id, { ...template }]))
    );
    setRoiDialog(selected);
  };

  const submitBatchWithRoi = async () => {
    if (!selectedCourse || !roiDialog || roiDialog.length === 0) return;
    const items = roiDialog.map((item) => ({
      course_id: selectedCourse.course_id,
      sub_id: item.sub_id,
      title: item.title,
      course_title: selectedCourse.course_title,
      roi: roiPolygon(
        roiBoxes[item.sub_id] || { x0: 0, y0: 0, x1: 1, y1: 1 }
      ),
    }));
    try {
      localStorage.setItem(
        `roi-template:${selectedCourse.course_id}`,
        JSON.stringify(roiTemplateBox)
      );
    } catch {
      // 忽略浏览器存储不可用
    }
    setRoiDialog(null);
    setBatchError("");
    setBatchTask(null);
    setBatchTaskId("");
    try {
      const result = await api.catalogBatch({ items, mode: "full" });
      setBatchTaskId(result.task_id);
      setBatchTask({
        status: "running",
        progress: { status: "running", detail: "已提交批量处理任务" },
      });
    } catch (err) {
      setBatchError(String(err));
    }
  };

  const runBatch = async (mode: "ppt" | "full") => {
    if (!selectedCourse || batchSelected.size === 0) return;
    setBatchError("");
    setBatchTask(null);
    setBatchTaskId("");
    const items = lectures
      .filter((item) => batchSelected.has(item.sub_id))
      .map((item) => ({
        course_id: selectedCourse.course_id,
        sub_id: item.sub_id,
        title: item.title,
        course_title: selectedCourse.course_title,
      }));
    try {
      const result = await api.catalogBatch({ items, mode });
      setBatchTaskId(result.task_id);
      setBatchTask({
        status: "running",
        progress: { status: "running", detail: "已提交批量任务" },
      });
    } catch (err) {
      setBatchError(String(err));
    }
  };

  const courseSummary = useMemo(() => {
    if (!selectedCourse) return "";
    const count = lectures.filter((item) => item.playback && item.url).length;
    return `${selectedCourse.lecturers || "未知教师"} · 秋季回放 ${count}/${lectures.length} 讲`;
  }, [selectedCourse, lectures]);

  return (
    <div className="catalog-overlay">
      <div className="catalog-shell">
        <header className="catalog-head">
          <div>
            <h2>全部课程</h2>
            <p className="muted">搜索 2026 秋季课程，直接在线观看或截取 PPT 画面。</p>
          </div>
          <button onClick={onClose}>返回书架</button>
        </header>

        <div className="catalog-body">
          <aside className="catalog-side">
            <div className="catalog-search">
              <input
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === "Enter") void search(0, false);
                }}
                placeholder="课程名、教师、课程号"
                autoFocus
              />
              <button className="primary" onClick={() => void search(0, false)}>
                搜索
              </button>
            </div>
            <div className="muted catalog-count">
              共 {total} 门课程{loading ? " · 加载中…" : ""}
            </div>
            {error && <div className="error">{error}</div>}
            <div className="catalog-course-list">
              {courses.map((course) => (
                <button
                  key={course.course_id}
                  className={`catalog-course ${selectedCourse?.course_id === course.course_id ? "active" : ""}`}
                  onClick={() => void openCourse(course)}
                >
                  <strong>{course.course_title || course.course_id}</strong>
                  <span>{course.lecturers || "未知教师"}</span>
                  <span className="muted">
                    回放 {course.autumn_playback_count} 讲 · 课程号 {course.course_id}
                  </span>
                </button>
              ))}
            </div>
            {courses.length < total && (
              <button onClick={() => void search(courses.length, true)} disabled={loading}>
                加载更多
              </button>
            )}
          </aside>

          <section className="catalog-main">
            {!selectedCourse && (
              <div className="catalog-empty">从左侧选择一门课程，查看讲次并在线播放。</div>
            )}
            {selectedCourse && (
              <>
                <div className="catalog-course-head">
                  <div>
                    <h3>{selectedCourse.course_title || selectedCourse.course_id}</h3>
                    <div className="muted">{courseSummary}</div>
                  </div>
                  <div className="row">
                    <button
                      onClick={() => void refreshLectures(selectedCourse)}
                      disabled={refreshing}
                      title="重新检查该课程是否有新回放"
                    >
                      {refreshing ? "刷新中…" : "刷新回放"}
                    </button>
                    <span className="muted">课程号 {selectedCourse.course_id}</span>
                  </div>
                </div>
                {refreshInfo && <div className="muted">{refreshInfo}</div>}
                {loadingCourse && <div className="muted">正在加载讲次…</div>}
                <div className="catalog-workspace">
                  <div className="catalog-lectures-wrap">
                    <div className="catalog-batch-bar">
                      <label>
                        <input
                          type="checkbox"
                          checked={
                            selectableLectures.length > 0 &&
                            batchSelected.size >= selectableLectures.length
                          }
                          onChange={toggleAllBatch}
                          disabled={selectableLectures.length === 0}
                        />
                        全选有回放
                      </label>
                      <span className="muted">已选 {batchSelected.size} 讲</span>
                      <button
                        onClick={() => void runBatch("ppt")}
                        disabled={batchSelected.size === 0 || batchTask?.status === "running"}
                        title="批量在线生成去重 PPT，不下载原视频"
                      >
                        批量生成 PPT
                      </button>
                      <button
                        className="primary"
                        onClick={openBatchRoi}
                        disabled={batchSelected.size === 0 || batchTask?.status === "running"}
                        title="先为每堂课框选黑板，再批量下载并运行完整处理流程"
                      >
                        批量下载并处理
                      </button>
                    </div>
                    {batchError && <div className="error">{batchError}</div>}
                    {batchTask && (
                      <div className="catalog-task catalog-batch-task">
                        <strong>批量状态：{batchTask.status}</strong>
                        <span>{batchTask.progress?.detail || ""}</span>
                        {batchTask.progress?.percent != null && (
                          <span>{Math.round(batchTask.progress.percent)}%</span>
                        )}
                        {batchTask.items && batchTask.items.length > 0 && (
                          <span>
                            完成 {batchTask.items.filter((item) => item.status === "complete").length}/
                            {batchTask.items.length}
                          </span>
                        )}
                        {batchTask.items?.some((item) => item.status === "failed") && (
                          <span className="error">
                            失败：
                            {batchTask.items
                              .filter((item) => item.status === "failed")
                              .map((item) => item.sub_id)
                              .join("、")}
                          </span>
                        )}
                      </div>
                    )}
                    <div className="catalog-lectures">
                      {lectures.map((lecture) => (
                        <div
                          key={lecture.sub_id}
                          className={`catalog-lecture-row ${selectedLecture?.sub_id === lecture.sub_id ? "active" : ""}`}
                        >
                          <input
                            type="checkbox"
                            aria-label={`选择 ${lecture.title || lecture.sub_id}`}
                            checked={batchSelected.has(lecture.sub_id)}
                            onChange={() => toggleBatch(lecture.sub_id)}
                            disabled={!lecture.playback || !lecture.url}
                          />
                          <button
                            className="catalog-lecture"
                            onClick={() => selectLecture(lecture)}
                            disabled={!lecture.playback || !lecture.url}
                          >
                            <strong>{lecture.title || lecture.sub_id}</strong>
                            <span className="muted">
                              {lecture.date || "—"} · {fmtDuration(lecture.duration)} ·{" "}
                              {lecture.playback && lecture.url ? "有回放" : "无回放"}
                            </span>
                          </button>
                        </div>
                      ))}
                    </div>
                  </div>

                  <div className="catalog-player">
                    {!selectedLecture && (
                      <div className="catalog-empty">选择左侧一个有回放的讲次开始播放。</div>
                    )}
                    {selectedLecture && (
                      <>
                        <div className="catalog-player-head">
                          <strong>{selectedLecture.title || selectedLecture.sub_id}</strong>
                          <span className="muted">
                            {selectedLecture.date} · {fmtDuration(selectedLecture.duration)}
                          </span>
                        </div>
                        {selectedLecture.url ? (
                          <video
                            ref={videoRef}
                            key={selectedLecture.sub_id}
                            src={selectedLecture.url}
                            controls
                            playsInline
                            preload="metadata"
                          />
                        ) : (
                          <div className="catalog-empty">该讲次没有在线回放。</div>
                        )}
                        <div className="catalog-controls">
                          <label>
                            时间点
                            <input
                              value={jumpText}
                              onChange={(event) => setJumpText(event.target.value)}
                              onKeyDown={(event) => {
                                if (event.key === "Enter") jump();
                              }}
                              placeholder="秒 / mm:ss / hh:mm:ss"
                            />
                          </label>
                          <button onClick={jump} disabled={!selectedLecture.url}>
                            跳转
                          </button>
                          <button
                            onClick={() => void captureFrame("ppt")}
                            disabled={frameLoading}
                            title="不下载完整视频，在线截取一帧"
                          >
                            {frameLoading ? "截取中…" : "截取 PPT 画面"}
                          </button>
                          <button
                            onClick={() => void captureFrame("teacher")}
                            disabled={frameLoading}
                            title="不下载完整视频，在线截取教师画面"
                          >
                            截取教师画面
                          </button>
                          <button
                            onClick={() => void capturePpt()}
                            disabled={task?.status === "running" || task?.status === "pausing"}
                            title="在线抽取 PPT 流并去重，不下载完整视频"
                          >
                            {task?.status === "running" && taskMode === "capture"
                              ? "截取 PPT 中…"
                              : "在线生成去重 PPT"}
                          </button>
                          <button
                            className="primary"
                            onClick={() => void processLecture()}
                            disabled={task?.status === "running" || task?.status === "pausing"}
                            title="下载原视频并运行 Studio 处理流程（ASR 需要完整视频）"
                          >
                            {task?.status === "running" && taskMode === "process"
                              ? "处理中…"
                              : "下载并处理"}
                          </button>
                        </div>
                        {(frameError || processError) && (
                          <div className="error">{frameError || processError}</div>
                        )}
                        {frameUrl && (
                          <div className="catalog-frame">
                            <div className="muted">
                              在线截帧（{frameKind === "ppt" ? "PPT" : "教师画面"}）
                            </div>
                            <img src={frameUrl} alt="在线截帧" />
                          </div>
                        )}
                        {task && (
                          <div className="catalog-task">
                            <strong>
                              {taskMode === "capture" ? "在线 PPT 截取" : "处理"}状态：{task.status}
                            </strong>
                            <span>{task.progress?.detail || ""}</span>
                            {task.progress?.percent != null && (
                              <span>{Math.round(task.progress.percent)}%</span>
                            )}
                          </div>
                        )}
                      </>
                    )}
                  </div>
                </div>
              </>
            )}
          </section>
        </div>
      </div>
      {roiDialog && selectedCourse && (
        <div className="roi-dialog-backdrop">
          <div className="roi-dialog">
            <header className="catalog-head">
              <div>
                <h2>批量框选黑板</h2>
                <p className="muted">
                  在每堂课的教师画面上拖拽框选黑板区域；不框选则黑板阶段会跳过。
                </p>
              </div>
              <button onClick={() => setRoiDialog(null)}>取消</button>
            </header>
            <div className="roi-template">
              <div className="roi-template-copy">
                <strong>统一黑板区域</strong>
                <span className="muted">
                  一般同一教室黑板位置不变：只框选一帧，然后套用到全部讲次。
                </span>
                <button
                  className="primary"
                  onClick={() =>
                    setRoiBoxes(
                      Object.fromEntries(
                        roiDialog.map((item) => [
                          item.sub_id,
                          { ...roiTemplateBox },
                        ])
                      )
                    )
                  }
                >
                  套用到全部 {roiDialog.length} 讲
                </button>
                <span className="muted">个别讲次可在下方微调。</span>
              </div>
              <div className="roi-template-picker">
                <RoiThumb
                  src={api.catalogFrameUrl(
                    selectedCourse.course_id,
                    roiDialog[0].sub_id,
                    60,
                    "teacher"
                  )}
                  box={roiTemplateBox}
                  onChange={setRoiTemplateBox}
                />
              </div>
            </div>
            <div className="roi-grid-title muted">逐讲微调（可选）</div>
            <div className="roi-grid">
              {roiDialog.map((lecture) => (
                <div className="roi-card" key={lecture.sub_id}>
                  <strong>{lecture.title || lecture.sub_id}</strong>
                  <span className="muted">
                    {lecture.date} · {fmtDuration(lecture.duration)}
                  </span>
                  <RoiThumb
                    src={api.catalogFrameUrl(
                      selectedCourse.course_id,
                      lecture.sub_id,
                      60,
                      "teacher"
                    )}
                    box={
                      roiBoxes[lecture.sub_id] || {
                        x0: 0,
                        y0: 0,
                        x1: 1,
                        y1: 1,
                      }
                    }
                    onChange={(box) =>
                      setRoiBoxes((previous) => ({
                        ...previous,
                        [lecture.sub_id]: box,
                      }))
                    }
                  />
                  <button
                    onClick={() =>
                      setRoiBoxes((previous) => ({
                        ...previous,
                        [lecture.sub_id]: { x0: 0, y0: 0, x1: 1, y1: 1 },
                      }))
                    }
                  >
                    重置为全画面
                  </button>
                </div>
              ))}
            </div>
            <div className="roi-dialog-actions">
              <button onClick={() => setRoiDialog(null)}>取消</button>
              <button className="primary" onClick={() => void submitBatchWithRoi()}>
                确认并开始批量处理（{roiDialog.length} 讲）
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
