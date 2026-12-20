import type {
  AppConfig,
  CatalogLecture,
  CatalogSearchResult,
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

const base = "/api";

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  const text = await response.text();
  const contentType = (response.headers.get("content-type") || "").toLowerCase();

  if (!response.ok) {
    let message = text || response.statusText;
    try {
      const data = JSON.parse(text) as { detail?: unknown; error?: unknown };
      const detail = data.detail ?? data.error;
      if (detail) {
        message = typeof detail === "string" ? detail : JSON.stringify(detail);
      }
    } catch {
      // 非 JSON 错误体，保留原文
    }
    throw new Error(message || `HTTP ${response.status}`);
  }

  if (!contentType.includes("application/json")) {
    throw new Error(
      "后端返回了 HTML 而不是 JSON。请关闭旧的 buaa-rec web 进程，" +
        "重新运行 python -m buaa_rec web（当前后端可能还是旧版本）。"
    );
  }
  return JSON.parse(text) as T;
}

export const api = {
  health: () =>
    request<{ ok: boolean; version: string; features?: string[] }>(
      `${base}/health`
    ),
  courses: () => request<CourseSummary[]>(`${base}/courses`),
  catalogCourses: (q: string, limit = 50, offset = 0) =>
    request<CatalogSearchResult>(
      `${base}/catalog/courses?q=${encodeURIComponent(q)}&limit=${limit}&offset=${offset}`
    ),
  catalogCourse: (courseId: string) =>
    request<{ course: import("./types").CatalogCourse; lectures: CatalogLecture[] }>(
      `${base}/catalog/courses/${encodeURIComponent(courseId)}`
    ),
  catalogRefresh: (courseId: string) =>
    request<{ course_id: string; stats: { added: number; updated: number }; lectures: CatalogLecture[] }>(
      `${base}/catalog/courses/${encodeURIComponent(courseId)}/refresh`,
      { method: "POST" }
    ),
  catalogFrameUrl: (
    courseId: string,
    subId: string,
    t: number,
    kind: "ppt" | "teacher" = "ppt"
  ) =>
    `${base}/catalog/frame?course_id=${encodeURIComponent(courseId)}&sub_id=${encodeURIComponent(subId)}&t=${t.toFixed(2)}&kind=${kind}`,
  catalogCapturePpt: (body: {
    course_id: string;
    sub_id: string;
    title?: string;
    course_title?: string;
    fps?: number;
  }) =>
    request<{ task_id: string }>(`${base}/catalog/capture-ppt`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  catalogBatch: (body: {
    items: {
      course_id: string;
      sub_id: string;
      title?: string;
      course_title?: string;
      roi?: number[][];
    }[];
    mode: "ppt" | "full";
    fps?: number;
  }) =>
    request<{ task_id: string }>(`${base}/catalog/batch`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  lectures: (course?: string) =>
    request<LectureSummary[]>(
      `${base}/lectures${course ? `?course=${encodeURIComponent(course)}` : ""}`
    ),
  createLecture: (form: FormData) =>
    request<{ ok: boolean; course: string; lecture: string; streams: number }>(
      `${base}/lectures`,
      { method: "POST", body: form }
    ),
  detail: (course: string, lecture: string) =>
    request<LectureDetail>(`${base}/lectures/${course}/${lecture}`),
  deleteLecture: (course: string, lecture: string) =>
    request<{ ok: boolean }>(`${base}/lectures/${course}/${lecture}`, {
      method: "DELETE",
    }),
  files: (course: string, lecture: string) =>
    request<FileItem[]>(`${base}/lectures/${course}/${lecture}/files`),
  exportGroup: (
    course: string,
    lecture: string,
    group: "slides" | "board" | "material" | "pack" | "report"
  ) => `${base}/lectures/${course}/${lecture}/export/${group}`,
  rois: (course: string, lecture: string) =>
    request<{ rois: Roi[] }>(`${base}/lectures/${course}/${lecture}/roi`),
  saveRoi: (course: string, lecture: string, roi: Roi) =>
    request<{ ok: boolean }>(`${base}/lectures/${course}/${lecture}/roi`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(roi),
    }),
  run: (
    course: string,
    lecture: string,
    body: {
      stages?: string[] | null;
      force?: boolean;
      backend?: string | null;
      stub_json?: string;
      fps?: number;
      segment_seconds?: number;
      max_segments?: number | null;
      chapterized?: boolean;
      repair?: boolean;
      repair_workers?: number;
    }
  ) =>
    request<{ task_id: string }>(`${base}/lectures/${course}/${lecture}/run`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  task: (id: string) => request<TaskStatus>(`${base}/tasks/${id}`),
  cancel: (id: string) =>
    request<{ ok: boolean }>(`${base}/tasks/${id}`, { method: "DELETE" }),
  config: () => request<AppConfig>(`${base}/config`),
  storage: () =>
    request<{ root: string; settings_path: string }>(`${base}/storage`),
  saveStorage: (root: string) =>
    request<{ ok: boolean; root: string; restart_required: boolean }>(
      `${base}/storage`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ root }),
      }
    ),
  saveConfig: (body: { base_url: string; model: string; api_key?: string }) =>
    request<{ ok: boolean; has_key: boolean }>(`${base}/config`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  spocLogin: (body: { username: string; password: string }) =>
    request<{
      ok: boolean;
      configured: boolean;
      headers: string[];
      spoc_token?: boolean;
      warning?: string;
    }>(`${base}/spoc/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  spocSession: () => request<SpocSession>(`${base}/spoc/session`),
  saveSpocSession: (body: {
    cookie?: string;
    headers?: Record<string, string>;
    curl?: string;
  }) =>
    request<{ ok: boolean; configured: boolean }>(`${base}/spoc/session`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  spocSemesters: () => request<SpocSemester[]>(`${base}/spoc/semesters`),
  spocCourses: (semester: string) =>
    request<SpocCourse[]>(
      `${base}/spoc/courses?semester=${encodeURIComponent(semester)}`
    ),
  spocResolve: (kcid: string) =>
    request<{ kcid: string; course_id: string | null }>(
      `${base}/spoc/resolve?kcid=${encodeURIComponent(kcid)}`
    ),
  spocLectures: (course: string) =>
    request<SpocLecture[]>(
      `${base}/spoc/lectures?course=${encodeURIComponent(course)}`
    ),
  spocImport: (body: { course: string; lecture: string; title?: string }) =>
    request<{ task_id: string }>(`${base}/spoc/import`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  spocBuild: (body: {
    course: string;
    lecture: string;
    title?: string;
    course_title?: string;
    roi?: { id: string; label: string; polygon: number[][] } | null;
    backend?: string | null;
    fps?: number;
    segment_seconds?: number;
    chapterized?: boolean;
    repair?: boolean;
    repair_workers?: number;
    skip_board?: boolean;
  }) =>
    request<{ task_id: string }>(`${base}/spoc/build`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  pauseTask: (id: string) =>
    request<{ ok: boolean }>(`${base}/tasks/${id}/pause`, {
      method: "POST",
    }),
  frameUrl: (course: string, lecture: string, stream: string, t: number) =>
    `${base}/lectures/${course}/${lecture}/frame?stream=${stream}&t=${t}`,
  pkgUrl: (course: string, lecture: string, path: string) =>
    `${base}/lectures/${course}/${lecture}/pkg/${path}`,
};
