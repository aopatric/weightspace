/**
 * typed client for the local-staging demo API under /api/demo.
 *
 * only reachable from the __DEMO_BUILD__ branch in main.ts, so a production
 * build drops this module entirely.
 */

import { ApiError } from './api';
import type { FetchLike } from './api';

/** response from GET /api/demo/status. */
export interface DemoStatus {
  readonly enabled: boolean;
}

/** response from POST /api/demo/users. */
export type DemoUsersResponse = Readonly<Record<string, unknown>>;

/** response from POST /api/demo/scores. */
export type DemoScoresResponse = Readonly<Record<string, unknown>>;

/** response from POST /api/demo/reset. */
export type DemoResetResponse = Readonly<Record<string, unknown>>;

/** the calls the demo panel needs; lets tests swap in a fake. */
export interface DemoApi {
  getStatus(): Promise<DemoStatus>;
  seedUsers(count: number): Promise<DemoUsersResponse>;
  seedScores(runs: number): Promise<DemoScoresResponse>;
  reset(): Promise<DemoResetResponse>;
}

/** options for constructing a DemoApiClient. */
export interface DemoApiClientOptions {
  readonly baseUrl?: string;
  readonly fetchFn?: FetchLike;
}

/** typed wrapper around /api/demo/*; every POST carries the CSRF headers. */
export class DemoApiClient implements DemoApi {
  private readonly baseUrl: string;
  private readonly fetchFn: FetchLike;

  constructor(options: DemoApiClientOptions = {}) {
    this.baseUrl = (options.baseUrl ?? '').replace(/\/+$/, '');
    this.fetchFn = options.fetchFn ?? ((input, init) => fetch(input, init));
  }

  private async request<T>(path: string, init: RequestInit): Promise<T> {
    const response = await this.fetchFn(`${this.baseUrl}${path}`, {
      ...init,
      credentials: 'same-origin',
    });
    if (!response.ok) {
      let detail = response.statusText || 'Request failed';
      try {
        const body = (await response.json()) as { detail?: unknown };
        if (typeof body.detail === 'string') {
          detail = body.detail;
        }
      } catch {
        // fallback to statusText when error response is not JSON.
      }
      throw new ApiError(response.status, detail);
    }
    return (await response.json()) as T;
  }

  private post<T>(path: string, body: Readonly<Record<string, unknown>>) {
    return this.request<T>(path, {
      method: 'POST',
      headers: {
        Accept: 'application/json',
        'Content-Type': 'application/json',
        'X-Demo-Request': '1',
      },
      body: JSON.stringify(body),
    });
  }

  /** reports whether demo mode is on; 404 (ApiError) when it is not. */
  getStatus(): Promise<DemoStatus> {
    return this.request<DemoStatus>('/api/demo/status', {
      method: 'GET',
      headers: { Accept: 'application/json' },
    });
  }

  /** creates `count` (1..50) demo users. */
  seedUsers(count: number): Promise<DemoUsersResponse> {
    return this.post<DemoUsersResponse>('/api/demo/users', { count });
  }

  /** records `runs` (1..500) random scored runs for existing demo users. */
  seedScores(runs: number): Promise<DemoScoresResponse> {
    return this.post<DemoScoresResponse>('/api/demo/scores', { runs });
  }

  /** deletes every demo user and, by cascade, their runs. */
  reset(): Promise<DemoResetResponse> {
    return this.post<DemoResetResponse>('/api/demo/reset', {});
  }
}
