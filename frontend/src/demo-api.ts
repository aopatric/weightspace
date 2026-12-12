/**
 * typed client for the local-staging demo API under /api/demo.
 *
 * only reachable from the __DEMO_BUILD__ branch in main.ts, so a production
 * build drops this module entirely.
 */

import { ApiError } from './api';
import type { FetchLike } from './api';

/** response from GET /api/demo/status; any other body means demo is off. */
export interface DemoStatus {
  readonly enabled: true;
}

/** one user created by POST /api/demo/users. */
export interface DemoUser {
  readonly user_id: number;
  readonly display_name: string;
}

/** response from POST /api/demo/users. */
export interface DemoUsersResponse {
  readonly created: number;
  readonly users: readonly DemoUser[];
}

/** response from POST /api/demo/scores (409 { detail } when no users). */
export interface DemoScoresResponse {
  readonly created: number;
  readonly solved: number;
}

/** response from POST /api/demo/reset. */
export interface DemoResetResponse {
  readonly deleted: number;
}

/** a 2xx demo response whose body does not match the expected shape. */
export class DemoResponseError extends Error {
  constructor(path: string) {
    super(`Unexpected response from ${path}`);
    this.name = 'DemoResponseError';
  }
}

type Parser<T> = (body: unknown) => T | null;

function isObject(v: unknown): v is Record<string, unknown> {
  return typeof v === 'object' && v !== null && !Array.isArray(v);
}

function isCount(v: unknown): v is number {
  return typeof v === 'number' && Number.isInteger(v) && v >= 0;
}

/** exported for tests; null when the body is not exactly a DemoStatus. */
export function parseStatus(body: unknown): DemoStatus | null {
  return isObject(body) && body.enabled === true ? { enabled: true } : null;
}

/** exported for tests; null when the body is not a DemoUsersResponse. */
export function parseUsers(body: unknown): DemoUsersResponse | null {
  if (!isObject(body) || !isCount(body.created) || !Array.isArray(body.users)) {
    return null;
  }
  const users: DemoUser[] = [];
  for (const u of body.users as unknown[]) {
    if (
      !isObject(u) ||
      !Number.isInteger(u.user_id) ||
      typeof u.display_name !== 'string'
    ) {
      return null;
    }
    users.push({ user_id: u.user_id as number, display_name: u.display_name });
  }
  return { created: body.created, users };
}

/** exported for tests; null when the body is not a DemoScoresResponse. */
export function parseScores(body: unknown): DemoScoresResponse | null {
  if (
    !isObject(body) ||
    !isCount(body.created) ||
    !isCount(body.solved) ||
    body.solved > body.created
  ) {
    return null;
  }
  return { created: body.created, solved: body.solved };
}

/** exported for tests; null when the body is not a DemoResetResponse. */
export function parseReset(body: unknown): DemoResetResponse | null {
  return isObject(body) && isCount(body.deleted)
    ? { deleted: body.deleted }
    : null;
}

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

  private async request<T>(
    path: string,
    init: RequestInit,
    parse: Parser<T>,
  ): Promise<T> {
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
    let body: unknown;
    try {
      body = await response.json();
    } catch {
      throw new DemoResponseError(path);
    }
    const parsed = parse(body);
    if (parsed === null) {
      throw new DemoResponseError(path);
    }
    return parsed;
  }

  private post<T>(
    path: string,
    body: Readonly<Record<string, unknown>>,
    parse: Parser<T>,
  ): Promise<T> {
    return this.request<T>(
      path,
      {
        method: 'POST',
        headers: {
          Accept: 'application/json',
          'Content-Type': 'application/json',
          'X-Demo-Request': '1',
        },
        body: JSON.stringify(body),
      },
      parse,
    );
  }

  /**
   * reports that demo mode is on; 404 (ApiError) when it is not, and
   * DemoResponseError for any body other than { enabled: true }.
   */
  getStatus(): Promise<DemoStatus> {
    return this.request(
      '/api/demo/status',
      { method: 'GET', headers: { Accept: 'application/json' } },
      parseStatus,
    );
  }

  /** creates `count` (1..50) demo users. */
  seedUsers(count: number): Promise<DemoUsersResponse> {
    return this.post('/api/demo/users', { count }, parseUsers);
  }

  /** records `runs` (1..500) random scored runs for existing demo users. */
  seedScores(runs: number): Promise<DemoScoresResponse> {
    return this.post('/api/demo/scores', { runs }, parseScores);
  }

  /** deletes every demo user and, by cascade, their runs. */
  reset(): Promise<DemoResetResponse> {
    return this.post('/api/demo/reset', {}, parseReset);
  }
}
