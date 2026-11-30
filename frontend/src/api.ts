/**
 * typed HTTP client for the weightspace FastAPI backend under /api.
 */

/** public user profile returned by /api/me. */
export interface UserProfile {
  readonly user_id: number;
  readonly display_name: string;
  readonly solved_level_ids: readonly string[];
  readonly best_scores: Readonly<Record<string, number>>;
}

/** response from GET /api/me. */
export interface MeResponse {
  readonly user: UserProfile | null;
}

/** response from POST /api/levels/{level_id}/start. */
export interface StartRunResponse {
  readonly run_id: string;
  readonly level_id: string;
  readonly started_at: string;
  readonly expires_at: string;
  readonly time_limit: number;
}

/** response from POST /api/runs/{run_id}/submit. */
export interface SubmitRunResponse {
  readonly run_id: string;
  readonly level_id: string;
  readonly score: number;
  readonly rows_correct: number;
  readonly total_rows: number;
  readonly worst_margin_units: number;
  readonly margin_bonus: number;
  readonly seconds_left: number;
  readonly submitted_at: string;
  readonly my_rank: number | null;
  readonly prev_rank: number | null;
  readonly prev_best_score: number | null;
}

/** single ranked entry on a level leaderboard. */
export interface LeaderboardEntry {
  readonly rank: number;
  readonly user_id: number;
  readonly display_name: string;
  readonly run_id: string;
  readonly score: number;
  readonly rows_correct: number;
  readonly total_rows: number;
  readonly worst_margin_units: number;
  readonly margin_bonus: number;
  readonly seconds_left: number;
  readonly submitted_at: string;
}

/** response from GET /api/levels/{level_id}/leaderboard. */
export interface LeaderboardResponse {
  readonly level_id: string;
  readonly entries: readonly LeaderboardEntry[];
  readonly total_players: number;
  readonly my_rank: number | null;
}

/** error raised when the backend returns a non-2xx HTTP status. */
export class ApiError extends Error {
  readonly status: number;
  readonly detail: string;

  constructor(status: number, detail: string) {
    super(`API error ${status}: ${detail}`);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
  }
}

export type FetchLike = (
  input: string,
  init?: RequestInit,
) => Promise<Response>;

/** options for constructing an ApiClient. */
export interface ApiClientOptions {
  readonly baseUrl?: string;
  readonly fetchFn?: FetchLike;
}

/** typed wrapper around weightspace's /api/* endpoints. */
export class ApiClient {
  private readonly baseUrl: string;
  private readonly fetchFn: FetchLike;

  constructor(options: ApiClientOptions = {}) {
    this.baseUrl = (options.baseUrl ?? '').replace(/\/+$/, '');
    this.fetchFn = options.fetchFn ?? ((input, init) => fetch(input, init));
  }

  private async requestJson<T>(
    path: string,
    init: RequestInit = {},
  ): Promise<T> {
    const headers = new Headers(init.headers);
    headers.set('Accept', 'application/json');
    if (init.body !== undefined && !headers.has('Content-Type')) {
      headers.set('Content-Type', 'application/json');
    }

    const response = await this.fetchFn(`${this.baseUrl}${path}`, {
      ...init,
      headers,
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

  /**
   * returns the GitHub OAuth sign-in URL to navigate the browser to.
   *
   * @returns relative or absolute path to /api/auth/github.
   */
  githubLoginUrl(): string {
    return `${this.baseUrl}/api/auth/github`;
  }

  /** fetches the current authenticated user, or null for guests. */
  async getMe(): Promise<UserProfile | null> {
    const data = await this.requestJson<MeResponse>('/api/me');
    return data.user;
  }

  /** revokes the current browser session cookie. */
  async logout(): Promise<void> {
    await this.requestJson<{ ok: boolean }>('/api/auth/logout', {
      method: 'POST',
    });
  }

  /** deletes the signed-in user's account and cascades all saved runs. */
  async deleteAccount(): Promise<void> {
    await this.requestJson<{ ok: boolean }>('/api/me', {
      method: 'DELETE',
    });
  }

  /** starts a server-timed run on levelId, replacing any prior active run. */
  async startRun(levelId: string): Promise<StartRunResponse> {
    const encoded = encodeURIComponent(levelId);
    return this.requestJson<StartRunResponse>(`/api/levels/${encoded}/start`, {
      method: 'POST',
    });
  }

  /** submits weights and biases for an active run to be scored by the server. */
  async submitRun(
    runId: string,
    weights: Readonly<Record<string, number>>,
    biases: Readonly<Record<string, number>>,
  ): Promise<SubmitRunResponse> {
    const encoded = encodeURIComponent(runId);
    return this.requestJson<SubmitRunResponse>(`/api/runs/${encoded}/submit`, {
      method: 'POST',
      body: JSON.stringify({ weights, biases }),
    });
  }

  /** abandons any active run for the current user without scoring it. */
  async abandonRun(): Promise<boolean> {
    const data = await this.requestJson<{ abandoned: boolean }>(
      '/api/runs/abandon',
      { method: 'POST' },
    );
    return data.abandoned;
  }

  /** fetches a paginated leaderboard slice and optional caller rank. */
  async getLeaderboard(
    levelId: string,
    limit = 20,
    offset = 0,
  ): Promise<LeaderboardResponse> {
    const encoded = encodeURIComponent(levelId);
    const params = new URLSearchParams({
      limit: String(limit),
      offset: String(offset),
    });
    return this.requestJson<LeaderboardResponse>(
      `/api/levels/${encoded}/leaderboard?${params.toString()}`,
    );
  }
}
