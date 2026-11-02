import { describe, it, expect, beforeEach, vi } from 'vitest';
import {
  api,
  ApiClientError,
  getAuthToken,
  setAuthToken,
  UNAUTHORIZED_EVENT,
  parseFastApiError,
} from './client';

describe('API Client', () => {
  beforeEach(() => {
    setAuthToken(null);
    vi.restoreAllMocks();
  });

  it('stores and retrieves token in memory and sessionStorage', () => {
    expect(getAuthToken()).toBeNull();
    setAuthToken('test-jwt-token');
    expect(getAuthToken()).toBe('test-jwt-token');
    expect(sessionStorage.getItem('relay_jwt_token')).toBe('test-jwt-token');

    setAuthToken(null);
    expect(getAuthToken()).toBeNull();
    expect(sessionStorage.getItem('relay_jwt_token')).toBeNull();
  });

  it('attaches Authorization header when token is present', async () => {
    setAuthToken('mock-bearer-token');

    const mockFetch = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => [{ id: '1', name: 'Test Key' }],
    });
    globalThis.fetch = mockFetch;

    await api.apiKeys.list();

    expect(mockFetch).toHaveBeenCalledTimes(1);
    const callArgs = mockFetch.mock.calls[0];
    const headers = callArgs[1].headers;
    expect(headers['Authorization']).toBe('Bearer mock-bearer-token');
  });

  it('clears token and triggers unauthorized event on 401', async () => {
    setAuthToken('expired-token');

    let eventFired = false;
    window.addEventListener(UNAUTHORIZED_EVENT, () => {
      eventFired = true;
    });

    globalThis.fetch = vi.fn().mockResolvedValue({
      ok: false,
      status: 401,
      json: async () => ({ detail: 'Token has expired' }),
    });

    await expect(api.endpoints.list()).rejects.toThrow('Session expired');
    expect(getAuthToken()).toBeNull();
    expect(eventFired).toBe(true);
  });

  it('correctly parses FastAPI validation error arrays', async () => {
    const mockResponse = {
      json: async () => ({
        detail: [
          { loc: ['body', 'password'], msg: 'String should have at least 8 characters' },
          { loc: ['body', 'email'], msg: 'value is not a valid email address' },
        ],
      }),
      status: 422,
    } as Response;

    const errorMsg = await parseFastApiError(mockResponse);
    expect(errorMsg).toContain('password: String should have at least 8 characters');
    expect(errorMsg).toContain('email: value is not a valid email address');
  });

  it('parses Retry-After header on 429 rate limit', async () => {
    globalThis.fetch = vi.fn().mockResolvedValue({
      ok: false,
      status: 429,
      headers: {
        get: (h: string) => (h === 'Retry-After' ? '30' : null),
      },
      json: async () => ({ detail: 'Rate limit exceeded: 100/100 requests in 60s window' }),
    });

    try {
      await api.events.ingest('whr_live_test', 'idemp_1', {
        type: 'test.event',
        payload: { test: true },
      });
      expect.unreachable('Should have thrown an ApiClientError');
    } catch (err) {
      expect(err).toBeInstanceOf(ApiClientError);
      const apiErr = err as ApiClientError;
      expect(apiErr.statusCode).toBe(429);
      expect(apiErr.retryAfter).toBe(30);
      expect(apiErr.message).toContain('Rate limit exceeded');
    }
  });
});

