export interface BBox {
  west: number;
  south: number;
  east: number;
  north: number;
}

export interface Collection {
  concept_id: string;
  short_name: string;
  title: string;
  summary: string;
  spatial_resolution?: string | null;
  temporal_resolution?: string | null;
  formats: string[];
  source: string;
}

export interface PlanEstimates {
  files: number;
  estimated_mb?: number | null;
  estimated_wall_min: number;
  estimated_cost_usd: number;
}

export interface CandidateAssessment {
  concept_id: string;
  short_name: string;
  granule_count: number;
  estimated_mb?: number | null;
  within_budget: boolean;
  batch_count?: number;
  batch_strategy?: string;
  scientifically_suitable: boolean;
  has_required_variables?: boolean;
  adapter_supported: boolean;
  spatial_resolution?: string | null;
  temporal_resolution?: string | null;
  reason?: string;
  selected: boolean;
}

export interface ExecutionBatchPlan {
  batch_index: number;
  batch_id: string;
  time_start: string;
  time_end: string;
  estimated_granules: number;
  estimated_download_mb?: number | null;
  estimated_storage_mb?: number | null;
  estimated_wall_min: number;
  within_batch_budget: boolean;
}

export interface WorkloadPlan {
  strategy: "single" | "daily" | "monthly" | "quarterly" | "annual";
  strategy_reason: string;
  collection_id: string;
  temporal_cadence: string;
  total_days: number;
  total_granules: number;
  total_estimated_download_mb?: number | null;
  total_estimated_storage_mb?: number | null;
  total_estimated_wall_min: number;
  max_batch_download_mb: number;
  max_total_download_mb: number;
  max_batches: number;
  max_concurrent_batches: number;
  max_aggregate_storage_mb: number;
  max_batch_files: number;
  batch_count: number;
  max_single_batch_mb?: number | null;
  exceeds_batch_budget: boolean;
  exceeds_total_budget: boolean;
  exceeds_batch_count: boolean;
  exceeds_storage_budget: boolean;
  executable: boolean;
  requires_incremental_execution: boolean;
  blocking_reasons: string[];
  alternatives: string[];
  batches: ExecutionBatchPlan[];
}

export interface JobBatchSummary {
  total_batches: number;
  completed_batches: number;
  failed_batches: number;
  pending_batches: number;
  strategy: string;
  batches: Array<{
    batch_index: number;
    batch_id: string;
    time_start: string;
    time_end: string;
    state: string;
    attempts: number;
  }>;
}

export interface PlanCardData {
  plan_id: string;
  conversation_id: string;
  user_id: string;
  region_label: string;
  bbox: BBox;
  time_start: string;
  time_end: string;
  collections: Collection[];
  selected_collection_id: string;
  granule_counts: Record<string, number>;
  confidence: string;
  coverage: Record<string, unknown>;
  resolution: Record<string, unknown>;
  estimates: PlanEstimates;
  method: string;
  limitations: string[];
  execution_path: "harmony_server" | "earthaccess_local";
  output_formats: string[];
  confirmed: boolean;
  confirmed_job_id?: string | null;
}

export interface PlanRequest {
  conversation_id?: string;
  place_name?: string;
  bbox?: BBox;
  month?: string;
  start_date?: string;
  end_date?: string;
  timezone?: string;
  scientific_intent?: string;
}

export interface ChatResponse {
  conversation_id: string;
  reply: string;
  slots: Record<string, unknown>;
  missing_slots: string[];
  candidates: Collection[];
  plan_card?: PlanCardData | null;
  tool_activity: string[];
}

export interface StageEvent {
  stage: string;
  state: string;
  message: string;
  at: string;
}

export interface ArtifactMeta {
  label: string;
  filename: string;
  bytes: number;
  sha256: string;
  verified?: boolean;
}

export interface ArtifactDownloadResponse {
  job_id: string;
  label: string;
  filename?: string | null;
  bytes?: number | null;
  sha256?: string | null;
  download_url: string;
  expires_in_s: number;
}

export interface ScientificSummary {
  plugin_id?: string;
  collection_id?: string;
  granule_ids?: string[];
  variable?: string;
  units?: string;
  crs?: string;
  spatial_resolution?: string;
  temporal_coverage?: string;
  qa_retained_pct?: number;
  valid_pixel_count?: number;
  mean?: number | null;
  min?: number | null;
  max?: number | null;
  std?: number | null;
}

export interface JobError {
  code?: string;
  message?: string;
  recoverable?: boolean;
}

export interface JobStatus {
  job_id: string;
  user_id: string;
  plan_id?: string | null;
  conversation_id?: string | null;
  state: "queued" | "running" | "validating" | "uploading" | "succeeded" | "failed" | "canceled";
  execution_path: string;
  stage?: string;
  stage_events?: StageEvent[];
  progress_pct: number;
  message: string;
  result_urls: string[];
  artifacts?: ArtifactMeta[];
  scientific_summary?: ScientificSummary | null;
  validation_status?: string;
  manifest_path?: string | null;
  report_path?: string | null;
  provenance_path?: string | null;
  batch_summary?: JobBatchSummary | null;
  errors?: JobError[];
  started_at?: string | null;
  completed_at?: string | null;
  created_at?: string;
  updated_at?: string;
}

export interface ScheduleItem {
  id: string;
  tz: string;
  state: string;
  version: number;
  last_run_at?: string | null;
  next_run_at?: string | null;
  definition: {
    name: string;
    collection_id: string;
    region_label: string;
    cadence: string;
  };
}

export interface SessionInfo {
  authenticated: boolean;
  user_id?: string | null;
  expires_at?: number | null;
}

export interface AuthConfig {
  owner_auth_configured: boolean;
  auth_mode: string;
}

export interface ScheduleRun {
  run_id: string;
  schedule_id: string;
  run_key: string;
  state: string;
  created_at: string;
  history: {
    notice?: string;
    granule_ids?: string[];
  };
}
