// Shapes mirror the FastAPI responses (see project4/docs/API_CONTRACT.md).

export type Mode = "demo" | "live";

export interface User {
  id: string;
  email: string;
  display_name: string;
  timezone: string;
  created_at: string;
  is_demo: boolean;
}

export interface Meta {
  mode: Mode;
  version: string;
  simulated: boolean;
  storage: "local-demo" | "database-demo" | "cloudflare-r2";
  /** "periodic" when a scheduler wakes the worker every few minutes (serverless hosting). */
  worker?: { schedule: "periodic" | "continuous"; period_minutes: number };
  default_timezone: string;
  limits: { video_bytes: number; image_bytes: number; thumbnail_bytes: number; images_per_project: number; account_bytes: number };
  public_stage_lead_minutes: number;
  late_grace_minutes: number;
  demo_faults: Record<string, string>;
  real_uploads_enabled: boolean;
  categories: Record<string, string>;
  angles: string[];
}

export type AssetKind = "image" | "video" | "thumbnail";
export type AssetState = "pending_upload" | "uploaded" | "verifying" | "ready" | "rejected" | "deleted";

export interface Asset {
  id: string;
  project_id: string;
  kind: AssetKind;
  angle: string | null;
  label: string;
  sort_order: number;
  original_filename: string;
  mime: string | null;
  declared_mime: string;
  size_bytes: number | null;
  declared_size: number;
  sha256: string | null;
  width: number | null;
  height: number | null;
  duration_ms: number | null;
  video_codec: string | null;
  audio_codec: string | null;
  state: AssetState;
  reject_reason: string | null;
  is_sample: boolean;
  created_at: string;
  verified_at: string | null;
}

export interface Project {
  id: string;
  name: string;
  brand: string;
  category: string;
  price_text: string;
  description: string;
  features: string[];
  target_audience: string;
  keywords: string[];
  version: number;
  created_at: string;
  updated_at: string;
  image_count?: number;
  video_count?: number;
  cover_asset_id?: string | null;
}

export interface ProjectDetail {
  project: Project;
  images: Asset[];
  videos: Asset[];
  thumbnails: Asset[];
  schedules: Schedule[];
}

export interface Usage {
  used_bytes: number;
  pending_bytes: number;
  limit_bytes: number;
  counts: Record<AssetKind, number>;
  limits: Meta["limits"];
  storage: string;
}

export interface Channel {
  id: string;
  mode: Mode;
  channel_id: string;
  channel_title: string;
  channel_handle: string | null;
  scopes: string[];
  status: "active" | "reconnect_required" | "disconnected";
  last_verified_at: string | null;
  last_error_code: string | null;
  created_at: string;
  updated_at: string;
  simulated: boolean;
  active_schedules: number;
}

export interface ChannelList {
  items: Channel[];
  mode: Mode;
  oauth_configured: boolean;
  scopes: { scope: string; explanation: string }[];
  notes: string[];
}

export type Tone = "ok" | "info" | "progress" | "warn" | "critical" | "neutral";
export type Group = "scheduled" | "pending" | "success" | "failed" | "cancelled" | "draft";

export interface Schedule {
  id: string;
  version: number;
  mode: Mode;
  project_id: string;
  project_name: string | null;
  video_id: string;
  thumbnail_id: string | null;
  video_filename: string | null;
  connection_id: string;
  channel_title: string | null;
  title: string;
  description: string;
  tags: string[];
  category_id: string;
  default_language: string | null;
  made_for_kids: boolean;
  contains_synthetic_media: boolean;
  target_visibility: "private" | "unlisted" | "public";
  release_strategy: "upload_at_time" | "publish_at_time";
  timezone: string;
  local_time: string;
  scheduled_at_utc: string;
  upload_after_utc: string;
  state: string;
  status_label: string;
  status_tone: Tone;
  status_group: Group;
  current_stage: string | null;
  review_reason: string | null;
  review_message: string | null;
  provider_video_id: string | null;
  youtube_url: string | null;
  simulated: boolean;
  observed: { privacy: string | null; publish_at: string | null; upload_status: string | null; processing_status: string | null; at: string | null };
  thumbnail_status: string;
  timestamps: Record<string, string | null>;
  pending_changes: Record<string, unknown> | null;
  last_error_code: string | null;
  last_error_message: string | null;
  demo_fault: string | null;
  job: { stage: string; state: string; attempts: number; stage_attempts: number; run_after: string | null; lease_until: string | null; last_error_code: string | null } | null;
  progress: { confirmed_bytes: number; total_bytes: number } | null;
  actions: string[];
}

export interface ActivityItem {
  id: string;
  type: string;
  at: string;
  resource_type?: string;
  resource_id?: string;
  details: Record<string, unknown>;
}

export interface Attempt {
  id: string;
  stage: string;
  started_at: string;
  ended_at: string | null;
  outcome: string | null;
  reason_code: string | null;
  reason: string | null;
  http_status: number | null;
  bytes_confirmed: number | null;
}

export interface WorkerStatus {
  status: "online" | "stale" | "stopped" | "never_seen";
  last_seen_at: string | null;
  mode: string | null;
}

export interface Dashboard {
  mode: Mode;
  server_time: string;
  counts: Record<Group, number>;
  counts_note: string;
  success_rate: { succeeded: number; finished: number; percent: number | null };
  next_7_days: number;
  project_count: number;
  upcoming: Schedule[];
  recent_published: Schedule[];
  channels: { id: string; channel_title: string; status: string; simulated: boolean; last_verified_at: string | null }[];
  worker: WorkerStatus;
  storage: Usage;
  activity: ActivityItem[];
}
