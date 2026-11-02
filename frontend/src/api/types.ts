export interface ApiError {
  message: string;
  statusCode: number;
  details?: string | Array<{ loc?: string[]; msg: string; type?: string }>;
  retryAfter?: number;
}

// ── Auth ─────────────────────────────────────────────────────────────
export interface SignupRequest {
  email: string;
  password: string; // min 8
}

export interface RequestOtpRequest {
  email: string;
  password: string;
}

export interface RequestOtpResponse {
  message: string;
  email: string;
  dev_otp?: string;
}

export interface VerifyOtpSignupRequest {
  email: string;
  password: string;
  otp: string; // 6-digit numeric
}

export interface SignupResponse {
  id: string;
  email: string;
  created_at: string;
}

export interface LoginRequest {
  email: string;
  password: string;
}

export interface LoginResponse {
  access_token: string;
  token_type: string;
}

// ── API Keys ─────────────────────────────────────────────────────────
export interface ApiKeyCreateRequest {
  name: string; // 1-100 chars
}

export interface ApiKeyCreateResponse {
  id: string;
  name: string;
  prefix: string;
  key: string; // Shown ONCE
  created_at: string;
}

export interface ApiKeyItem {
  id: string;
  name: string;
  prefix: string;
  created_at: string;
  revoked_at: string | null;
}

// ── Endpoints ────────────────────────────────────────────────────────
export type EndpointStatus = 'active' | 'disabled';

export interface EndpointCreateRequest {
  url: string;
  event_types?: string[]; // empty = all events
}

export interface EndpointCreateResponse {
  id: string;
  url: string;
  secret: string; // Shown ONCE (whsec_...)
  event_types: string[];
  status: EndpointStatus;
  created_at: string;
  updated_at: string;
}

export interface EndpointItem {
  id: string;
  url: string;
  event_types: string[];
  status: EndpointStatus;
  consecutive_failures: number;
  paused_until: string | null;
  created_at: string;
  updated_at: string;
}

export interface EndpointUpdateRequest {
  url?: string;
  event_types?: string[];
  status?: EndpointStatus;
}

// ── Events ───────────────────────────────────────────────────────────
export interface EventItem {
  id: string;
  type: string;
  payload: Record<string, unknown> | unknown[];
  idempotency_key: string;
  created_at: string;
}

export interface EventDetailItem extends EventItem {
  delivery_count: number;
}

export interface EventIngestRequest {
  type: string;
  payload: Record<string, unknown> | unknown[];
}

export interface EventIngestResponse {
  id: string;
  type: string;
  payload: Record<string, unknown> | unknown[];
  idempotency_key: string;
  created_at: string;
  statusText?: string;
  isDuplicate?: boolean;
}

// ── Deliveries ───────────────────────────────────────────────────────
export type DeliveryStatus = 'pending' | 'in_flight' | 'succeeded' | 'dead';

export interface DeliveryItem {
  id: string;
  event_id: string;
  endpoint_id: string;
  status: DeliveryStatus;
  attempt_count: number;
  next_attempt_at: string | null;
  last_error: string | null;
  created_at: string;
  updated_at: string;
}

export interface DeliveryAttemptItem {
  id: string;
  delivery_id: string;
  attempt_no: number;
  started_at: string;
  duration_ms: number;
  response_status: number | null;
  error: string | null;
}

// ── Health ───────────────────────────────────────────────────────────
export interface HealthResponse {
  status: string;
  db: string;
  redis: string;
}

