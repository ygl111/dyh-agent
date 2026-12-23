export interface ApiErrorBody {
  code: string;
  message: string;
  request_id?: string | null;
}

export interface LoginResponse {
  access_token: string;
  token_type: string;
  expires_at: string;
}

export interface CurrentUser {
  id: string;
  email: string;
  display_name: string;
  organization_id: string;
  organization_name: string;
  role: string;
}

export interface DashboardSummary {
  resume_total: number;
  resume_parsed: number;
  resume_failed: number;
  job_total: number;
  match_completed: number;
  needs_review: number;
}

export interface ResumeListItem {
  id: string;
  filename: string;
  media_type: string;
  size_bytes: number;
  status: string;
  scan_suspected: boolean;
  error_code?: string | null;
  error_detail?: string | null;
  created_at: string;
}

export interface ResumeListResponse {
  items: ResumeListItem[];
  total: number;
  offset: number;
  limit: number;
}

export interface ResumeStatus {
  id: string;
  status: string;
  current_step?: string | null;
  attempt_count: number;
  error_code?: string | null;
  error_detail?: string | null;
  updated_at: string;
}

export interface EvidenceRef {
  block_id: string;
  location: string;
  quote: string;
}

export interface ResumeDetail extends ResumeListItem {
  quality_flags: Record<string, unknown>;
  page_count?: number | null;
  text_char_count?: number | null;
  profile?: Record<string, unknown> | null;
  profile_version?: number | null;
  text_blocks: Array<{
    id: string;
    sequence_no: number;
    location: string;
    page_no?: number | null;
    block_type: string;
  }>;
}

export interface JobRequirementsInput {
  must_have_skills: string[];
  preferred_skills: string[];
  min_relevant_experience_years?: number | null;
  project_requirements: string[];
  other_conditions: string[];
}

export interface JobVersion {
  id: string;
  version_no: number;
  title: string;
  description: string;
  responsibilities: string[];
  status: string;
  source: string;
  created_at: string;
  requirements: Array<{
    id: string;
    sequence_no: number;
    requirement_type: string;
    importance: string;
    description: string;
    canonical_skill?: string | null;
    min_years?: number | null;
    weight: number;
  }>;
}

export interface JobItem {
  id: string;
  title: string;
  status: string;
  current_version_id: string;
  current_version_no: number;
  created_at: string;
  updated_at: string;
}

export interface JobDetail {
  id: string;
  title: string;
  status: string;
  current_version_id: string;
  current_version: JobVersion;
  created_at: string;
  updated_at: string;
}

export interface JobListResponse {
  items: JobItem[];
  total: number;
}

export interface MatchItem {
  id: string;
  status: string;
  candidate_id: string;
  resume_id: string;
  resume_filename: string;
  resume_profile_id: string;
  profile_version_no: number;
  job_version_id: string;
  job_version_no: number;
  job_title: string;
  match_score?: number | null;
  evidence_coverage?: number | null;
  explanation_status: string;
  algorithm_version: string;
  created_at: string;
  finished_at?: string | null;
}

export interface MatchListResponse {
  items: MatchItem[];
  total: number;
}

export interface MatchReport {
  id: string;
  status: string;
  candidate_id: string;
  resume_id: string;
  resume_profile_id: string;
  profile_version_no: number;
  job_version_id: string;
  job_version_no: number;
  algorithm_version: string;
  created_at: string;
  finished_at?: string | null;
  match_score?: number | null;
  evidence_coverage?: number | null;
  requirement_summary: {
    total_requirement_count: number;
    evaluated_requirement_count: number;
    not_found_count: number;
    unknown_count: number;
    supported_requirement_count: number;
    evidence_coverage_percent: number;
    coverage_basis: string;
    low_confidence: boolean;
    low_confidence_threshold_percent: number;
  };
  dimension_scores: Record<string, number | null>;
  calculation_details: Record<string, unknown>;
  semantic_available: boolean;
  semantic_error_code?: string | null;
  explanation_status: string;
  explanation?: {
    strengths: string[];
    skill_gaps: string[];
    relevant_projects: string[];
    verification_needed: string[];
  } | null;
  results: Array<{
    requirement_id: string;
    requirement_type: string;
    description: string;
    dimension: string;
    status: string;
    rule_score?: number | null;
    semantic_score?: number | null;
    combined_score?: number | null;
    explanation_code: string;
    evidences: Array<{
      text_block_id: string;
      location: string;
      quote: string;
      source_content_hash?: string | null;
      evidence_role: string;
      retrieval_score?: number | null;
    }>;
  }>;
  disclaimer: string;
}

export interface TaskListResponse {
  summary: {
    total: number;
    pending: number;
    processing: number;
    succeeded: number;
    partial: number;
    failed: number;
    needs_review: number;
    ocr_required: number;
  };
  items: Array<{
    id: string;
    resume_id: string;
    filename: string;
    generation: number;
    status: string;
    current_step: string;
    attempt_count: number;
    recovered_count: number;
    degraded: boolean;
    duration_ms?: number | null;
    error_code?: string | null;
    error_detail?: string | null;
    created_at: string;
    updated_at: string;
  }>;
  total: number;
}

export interface ProviderStatus {
  provider: string;
  model: string | null;
  is_fallback: boolean;
  key_configured: boolean;
  enabled: boolean;
  max_attempts: number;
  budget_mode: string | null;
  budget_currency: string | null;
  batch_limit: string | null;
  latest_status: string | null;
  latest_latency_ms: number | null;
  latest_at: string | null;
  latest_error: string | null;
  latest_http: number | null;
  latest_valid: boolean | null;
  takeover_count: number | null;
  valid_takeovers: number | null;
}

export interface ModelStatus {
  providers: ProviderStatus[];
  unknown_count: number;
  encrypted_unexpired: number;
  max_http_requests: number | null;
  primary_provider: string;
  primary_model: string;
  fallback_configured: boolean;
  fallback_provider?: string | null;
  fallback_model?: string | null;
  latest_call_succeeded?: boolean | null;
  latest_call_at?: string | null;
  recent_timeout_count: number;
  recent_retry_count: number;
  recent_failure_code?: string | null;
  recent_failure_at?: string | null;
  switches: Array<{
    request_id: string;
    purpose: string;
    provider: string;
    model: string;
    reason?: string | null;
    status: string;
    occurred_at: string;
    latency_ms: number | null;
    http_status: number | null;
    pydantic_valid: boolean | null;
  }>;
}
