import { apiSession } from '@/services/api/session';

export const API_CONFIG = {
  baseUrl: import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000/api/v1',
  mode: (import.meta.env.VITE_APP_MODE as 'mock' | 'api') || 'mock',
  timeoutMs: 12000,
};

/** True when the app talks to the FastAPI backend instead of the local demo data. */
export const isApiMode = (): boolean => API_CONFIG.mode === 'api';

export class ApiError extends Error {
  readonly statusCode: number;
  readonly errorCode?: string;

  constructor(message: string, statusCode = 500, errorCode?: string) {
    super(message);
    this.name = 'ApiError';
    this.statusCode = statusCode;
    this.errorCode = errorCode;
  }
}

export function normalizeApiError(error: unknown): ApiError {
  if (error instanceof ApiError) return error;
  if (error instanceof Error) {
    if (error.name === 'AbortError') {
      return new ApiError('Request timed out. Please try again.', 408, 'REQUEST_TIMEOUT');
    }
    if (error instanceof TypeError) {
      return new ApiError(
        'Cannot reach the Campus Pantry server. Check that the backend is running.',
        0,
        'NETWORK_ERROR'
      );
    }
    return new ApiError(error.message, 500, 'UNKNOWN_ERROR');
  }
  return new ApiError('An unexpected network error occurred.', 500, 'UNKNOWN_ERROR');
}

type FastApiValidationItem = { loc?: (string | number)[]; msg?: string };

/** FastAPI sends `detail` as a string (HTTPException) or a list (422 validation errors). */
function messageFromBody(body: unknown, status: number): string {
  const detail = (body as { detail?: unknown } | null)?.detail;
  if (typeof detail === 'string' && detail) return detail;
  if (Array.isArray(detail) && detail.length > 0) {
    return (detail as FastApiValidationItem[])
      .map((item) => {
        const field = item.loc && item.loc.length > 1 ? String(item.loc[item.loc.length - 1]) : '';
        const msg = (item.msg || 'is invalid').replace(/^Value error, /, '');
        return field ? `${field}: ${msg}` : msg;
      })
      .join('; ');
  }
  return `Request failed with HTTP ${status}`;
}

export async function apiRequest<T>(
  endpoint: string,
  options: RequestInit = {}
): Promise<T> {
  const token = apiSession.getToken();
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), API_CONFIG.timeoutMs);
  const abortFromCaller = () => controller.abort();
  if (options.signal?.aborted) controller.abort();
  else options.signal?.addEventListener('abort', abortFromCaller, { once: true });

  const headers: Record<string, string> = {
    ...(options.body !== undefined ? { 'Content-Type': 'application/json' } : {}),
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...((options.headers as Record<string, string>) || {}),
  };

  try {
    const response = await fetch(`${API_CONFIG.baseUrl}${endpoint}`, {
      ...options,
      headers,
      signal: controller.signal,
    });

    if (!response.ok) {
      const text = await response.text().catch(() => '');
      let body: unknown = null;
      try {
        body = text ? JSON.parse(text) : null;
      } catch {
        body = { detail: text };
      }
      if (response.status === 401 && token) apiSession.notifyUnauthorized();
      throw new ApiError(messageFromBody(body, response.status), response.status);
    }

    if (response.status === 204) return undefined as T;
    const text = await response.text();
    return (text ? JSON.parse(text) : undefined) as T;
  } catch (err) {
    throw normalizeApiError(err);
  } finally {
    clearTimeout(timer);
    options.signal?.removeEventListener('abort', abortFromCaller);
  }
}

/** JSON helpers so callers don't repeat method/body boilerplate. */
export const api = {
  get: <T>(endpoint: string) => apiRequest<T>(endpoint),
  post: <T>(endpoint: string, body?: unknown) =>
    apiRequest<T>(endpoint, { method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) }),
  patch: <T>(endpoint: string, body: unknown) =>
    apiRequest<T>(endpoint, { method: 'PATCH', body: JSON.stringify(body) }),
  put: <T>(endpoint: string, body?: unknown) =>
    apiRequest<T>(endpoint, { method: 'PUT', body: body === undefined ? undefined : JSON.stringify(body) }),
  delete: <T>(endpoint: string) => apiRequest<T>(endpoint, { method: 'DELETE' }),
};
