import {
  ApiKeyCreateRequest,
  ApiKeyCreateResponse,
  ApiKeyItem,
  DeliveryAttemptItem,
  DeliveryItem,
  DeliveryStatus,
  EndpointCreateRequest,
  EndpointCreateResponse,
  EndpointItem,
  EndpointUpdateRequest,
  EventDetailItem,
  EventIngestRequest,
  EventIngestResponse,
  EventItem,
  HealthResponse,
  LoginRequest,
  LoginResponse,
  RequestOtpRequest,
  RequestOtpResponse,
  SignupRequest,
  SignupResponse,
  VerifyOtpSignupRequest,
} from './types';

export class ApiClientError extends Error {
  statusCode: number;
  details?: unknown;
  retryAfter?: number;

  constructor(message: string, statusCode: number, details?: unknown, retryAfter?: number) {
    super(message);
    this.name = 'ApiClientError';
    this.statusCode = statusCode;
    this.details = details;
    this.retryAfter = retryAfter;
  }
}

// ── In-Memory Token Cache backed by sessionStorage ──────────────────────
const TOKEN_STORAGE_KEY = 'relay_jwt_token';
let inMemoryToken: string | null = null;

try {
  inMemoryToken = sessionStorage.getItem(TOKEN_STORAGE_KEY);
} catch {
  inMemoryToken = null;
}

export const getAuthToken = (): string | null => inMemoryToken;

export const setAuthToken = (token: string | null): void => {
  inMemoryToken = token;
  try {
    if (token) {
      sessionStorage.setItem(TOKEN_STORAGE_KEY, token);
    } else {
      sessionStorage.removeItem(TOKEN_STORAGE_KEY);
    }
  } catch {
    // Ignore storage quota/permission errors
  }
};

// ── Global 401 Unauthorized Event Listener ──────────────────────────────
export const UNAUTHORIZED_EVENT = 'webhook-relay:unauthorized';

export const triggerUnauthorized = (message = 'Session expired. Please log in again.') => {
  setAuthToken(null);
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent(UNAUTHORIZED_EVENT, { detail: { message } }));
  }
};

// ── Base URL Configuration ──────────────────────────────────────────────
export const getBaseUrl = (): string => {
  const envUrl = import.meta.env.VITE_API_URL;
  if (envUrl) {
    return envUrl.replace(/\/+$/, '');
  }
  // Default fallback is /api which is proxied by Vite in dev and Nginx in prod
  return '/api';
};

// ── FastAPI Error Normalizer ────────────────────────────────────────────
export const parseFastApiError = async (response: Response): Promise<string> => {
  try {
    const data = await response.json();
    if (data && typeof data === 'object') {
      const detail = data.detail;
      if (typeof detail === 'string') {
        return detail;
      }
      if (Array.isArray(detail)) {
        // FastAPI / Pydantic validation error array
        return detail
          .map((item) => {
            if (typeof item === 'string') return item;
            const field = item.loc ? item.loc.slice(1).join('.') : '';
            return field ? `${field}: ${item.msg}` : item.msg;
          })
          .join(', ');
      }
      if (detail && typeof detail === 'object') {
        return JSON.stringify(detail);
      }
      if (data.message) {
        return String(data.message);
      }
    }
    return `Request failed with status ${response.status}`;
  } catch {
    return response.statusText || `Request failed with status ${response.status}`;
  }
};

// ── Core Fetch Request ──────────────────────────────────────────────────
interface RequestOptions extends RequestInit {
  params?: Record<string, string | number | boolean | undefined | null>;
  skipAuth?: boolean;
}

export async function request<T>(endpoint: string, options: RequestOptions = {}): Promise<T> {
  const { params, skipAuth, headers = {}, ...fetchOptions } = options;
  const baseUrl = getBaseUrl();
  const cleanEndpoint = endpoint.startsWith('/') ? endpoint : `/${endpoint}`;

  // Build Query String
  const url = new URL(`${baseUrl}${cleanEndpoint}`, typeof window !== 'undefined' ? window.location.origin : 'http://localhost');
  if (params) {
    Object.entries(params).forEach(([key, val]) => {
      if (val !== undefined && val !== null) {
        url.searchParams.append(key, String(val));
      }
    });
  }

  const reqHeaders: Record<string, string> = {
    Accept: 'application/json',
    ...(headers as Record<string, string>),
  };

  if (!skipAuth) {
    const token = getAuthToken();
    if (token) {
      reqHeaders['Authorization'] = `Bearer ${token}`;
    }
  }

  if (fetchOptions.body && !(fetchOptions.body instanceof FormData) && !reqHeaders['Content-Type']) {
    reqHeaders['Content-Type'] = 'application/json';
  }

  const response = await fetch(url.toString(), {
    ...fetchOptions,
    headers: reqHeaders,
  });

  // Handle 401 Unauthorized
  if (response.status === 401 && !skipAuth) {
    triggerUnauthorized();
    throw new ApiClientError('Session expired. Please log in again.', 401);
  }

  // Handle No Content
  if (response.status === 204) {
    return undefined as unknown as T;
  }

  // Handle Errors
  if (!response.ok) {
    let retryAfter: number | undefined;
    const retryHeader = response.headers.get('Retry-After');
    if (retryHeader) {
      retryAfter = parseInt(retryHeader, 10);
    }

    const errorMessage = await parseFastApiError(response);
    throw new ApiClientError(errorMessage, response.status, undefined, retryAfter);
  }

  return response.json();
}

// ── Domain API Methods ──────────────────────────────────────────────────
export const api = {
  auth: {
    requestOtp: (data: RequestOtpRequest) =>
      request<RequestOtpResponse>('/auth/request-otp', {
        method: 'POST',
        body: JSON.stringify(data),
        skipAuth: true,
      }),

    verifyOtp: (data: VerifyOtpSignupRequest) =>
      request<SignupResponse>('/auth/verify-otp', {
        method: 'POST',
        body: JSON.stringify(data),
        skipAuth: true,
      }),

    signup: (data: SignupRequest) =>
      request<SignupResponse>('/auth/signup', {
        method: 'POST',
        body: JSON.stringify(data),
        skipAuth: true,
      }),

    login: (data: LoginRequest) =>
      request<LoginResponse>('/auth/login', {
        method: 'POST',
        body: JSON.stringify(data),
        skipAuth: true,
      }),
  },

  apiKeys: {
    list: () => request<ApiKeyItem[]>('/api-keys'),

    create: (data: ApiKeyCreateRequest) =>
      request<ApiKeyCreateResponse>('/api-keys', {
        method: 'POST',
        body: JSON.stringify(data),
      }),

    revoke: (id: string) =>
      request<void>(`/api-keys/${id}`, {
        method: 'DELETE',
      }),
  },

  endpoints: {
    list: () => request<EndpointItem[]>('/endpoints'),

    get: (id: string) => request<EndpointItem>(`/endpoints/${id}`),

    create: (data: EndpointCreateRequest) =>
      request<EndpointCreateResponse>('/endpoints', {
        method: 'POST',
        body: JSON.stringify(data),
      }),

    update: (id: string, data: EndpointUpdateRequest) =>
      request<EndpointItem>(`/endpoints/${id}`, {
        method: 'PATCH',
        body: JSON.stringify(data),
      }),

    delete: (id: string) =>
      request<void>(`/endpoints/${id}`, {
        method: 'DELETE',
      }),
  },

  events: {
    list: (params?: { type?: string; limit?: number; offset?: number }) =>
      request<EventItem[]>('/events', { params }),

    get: (id: string) => request<EventDetailItem>(`/events/${id}`),

    // Ingestion uses raw API Key & Idempotency-Key
    ingest: async (
      apiKey: string,
      idempotencyKey: string,
      data: EventIngestRequest
    ): Promise<EventIngestResponse> => {
      const baseUrl = getBaseUrl();
      const url = `${baseUrl}/events`;

      const response = await fetch(url, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'X-API-Key': apiKey,
          'Idempotency-Key': idempotencyKey,
        },
        body: JSON.stringify(data),
      });

      let retryAfter: number | undefined;
      const retryHeader = response.headers.get('Retry-After');
      if (retryHeader) {
        retryAfter = parseInt(retryHeader, 10);
      }

      if (!response.ok) {
        const errorMsg = await parseFastApiError(response);
        throw new ApiClientError(errorMsg, response.status, undefined, retryAfter);
      }

      const body = await response.json();
      return {
        ...body,
        isDuplicate: response.status === 200,
        statusText: response.status === 202 ? '202 Accepted' : '200 Duplicate Replay',
      };
    },
  },

  deliveries: {
    summary: () => request<Record<DeliveryStatus, number>>('/deliveries/summary'),

    list: (params?: { status?: DeliveryStatus; limit?: number; offset?: number; event_id?: string }) =>
      request<DeliveryItem[]>('/deliveries', { params }),

    getAttempts: (id: string) =>
      request<DeliveryAttemptItem[]>(`/deliveries/${id}/attempts`),

    replay: (id: string) =>
      request<DeliveryItem>(`/deliveries/${id}/replay`, {
        method: 'POST',
      }),
  },

  health: {
    check: () => request<HealthResponse>('/health', { skipAuth: true }),
  },
};

