export interface StreamEntry {
  role: string;
  status: string;
  size: number | null;
  path: string;
  offset: number;
}

export interface StageRecord {
  status?: string;
  updated_at?: string;
  error?: string;
  count?: number;
}

export interface Manifest {
  schema_version: number;
  lecture_id: string;
  updated_at: string;
  streams: StreamEntry[];
  stages: Record<string, StageRecord>;
}

export interface Meta {
  schema_version: number;
  course: { id: string; title: string };
  lecture: { id: string; title: string; source: string; captured_at: string };
  language: string;
}

export interface LectureDetail {
  meta: Meta;
  manifest: Manifest;
}

export interface CourseSummary {
  course: string;
  title: string;
  lectures: number;
}

export interface LectureSummary {
  course: string;
  lecture: string;
  title: string;
  course_title: string;
  stages: Record<string, string | null>;
  streams: { role: string; status: string; size: number | null }[];
}

export interface FileItem {
  path: string;
  size: number;
  url: string;
}

export interface CatalogCourse {
  course_id: string;
  course_title: string;
  lecturers: string;
  n: number;
  autumn_n: number;
  playback_count: number;
  autumn_playback_count: number;
  first_autumn_date: string;
  last_autumn_date: string;
  autumn_duration_hours: number | null;
}

export interface CatalogLecture {
  course_id: string;
  course_title: string;
  sub_id: string;
  title: string;
  date: string;
  is_autumn: boolean;
  playback: boolean;
  duration: number | null;
  url: string;
}

export interface CatalogSearchResult {
  total: number;
  limit: number;
  offset: number;
  items: CatalogCourse[];
}

export interface Roi {
  id: string;
  label: string;
  polygon: number[][];
}

export interface TaskProgress {
  stage?: string | null;
  status?: string;
  current?: number;
  total?: number;
  processed?: number;
  percent?: number | null;
  detail?: string;
}

export interface TaskStatus {
  status: string;
  result?: Record<string, string>;
  error?: string;
  progress?: TaskProgress;
  items?: { course_id: string; sub_id: string; status: string; error: string }[];
}

export interface AppConfig {
  base_url: string;
  model: string;
  has_key: boolean;
}

export interface SpocSemester {
  xnxq: string;
  name: string;
  current: boolean;
}

export interface SpocCourse {
  kcid: string;
  title: string;
  code: string;
  teacher: string;
  semester: string;
  classroom_id?: string | null;
  has_classroom?: boolean;
}

export interface SpocSession {
  configured: boolean;
  cookie_count: number;
  headers: string[];
  spoc_token?: boolean;
}

export interface SpocLecture {
  sub_id: string;
  title: string;
  start_at: string;
  duration: number | null;
  teacher_url: string | null;
  thumbnail: string | null;
  has_recording: boolean;
  status: string;
}
