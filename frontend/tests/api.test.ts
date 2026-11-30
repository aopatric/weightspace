import { describe, expect, it } from 'vitest';

import { ApiClient, ApiError } from '../src/api';
import type { FetchLike } from '../src/api';

interface RecordedCall {
  url: string;
  init: RequestInit | undefined;
}

function makeMockFetch(
  status: number,
  body: unknown,
  isJson = true,
): { fetchFn: FetchLike; calls: RecordedCall[] } {
  const calls: RecordedCall[] = [];
  const fetchFn: FetchLike = (url, init) => {
    calls.push({ url, init });
    const payload = isJson ? JSON.stringify(body) : String(body);
    return Promise.resolve(
      new Response(payload, {
        status,
        headers: isJson ? { 'Content-Type': 'application/json' } : {},
      }),
    );
  };
  return { fetchFn, calls };
}

describe('ApiClient', () => {
  it('builds github login URL and handles /api/me for guests and users', async () => {
    const guestMock = makeMockFetch(200, { user: null });
    const guestClient = new ApiClient({
      baseUrl: 'https://example.com/',
      fetchFn: guestMock.fetchFn,
    });
    expect(guestClient.githubLoginUrl()).toBe(
      'https://example.com/api/auth/github',
    );
    expect(await guestClient.getMe()).toBeNull();
    expect(guestMock.calls[0]?.url).toBe('https://example.com/api/me');
    expect(guestMock.calls[0]?.init?.credentials).toBe('same-origin');

    const userMock = makeMockFetch(200, {
      user: {
        user_id: 7,
        display_name: 'alice',
        solved_level_ids: ['not'],
        best_scores: { not: 2580 },
      },
    });
    const userClient = new ApiClient({ fetchFn: userMock.fetchFn });
    expect(await userClient.getMe()).toEqual({
      user_id: 7,
      display_name: 'alice',
      solved_level_ids: ['not'],
      best_scores: { not: 2580 },
    });
  });

  it('sends POST/DELETE requests for auth and run lifecycle endpoints', async () => {
    const startMock = makeMockFetch(200, {
      run_id: 'r-1',
      level_id: 'not',
      started_at: '2026-11-29T12:00:00Z',
      expires_at: '2026-11-29T12:01:30Z',
      time_limit: 90,
    });
    const startClient = new ApiClient({ fetchFn: startMock.fetchFn });
    const started = await startClient.startRun('not');
    expect(started.run_id).toBe('r-1');
    expect(startMock.calls[0]?.url).toBe('/api/levels/not/start');
    expect(startMock.calls[0]?.init?.method).toBe('POST');

    const submitMock = makeMockFetch(200, {
      run_id: 'r-1',
      level_id: 'not',
      score: 2580,
      rows_correct: 2,
      total_rows: 2,
      worst_margin_units: 10,
      margin_bonus: 500,
      seconds_left: 80,
      submitted_at: '2026-11-29T12:00:10Z',
      my_rank: 1,
    });
    const submitClient = new ApiClient({ fetchFn: submitMock.fetchFn });
    const submitted = await submitClient.submitRun(
      'r-1',
      { 'x1-y': -20 },
      { y: 10 },
    );
    expect(submitted.score).toBe(2580);
    expect(submitMock.calls[0]?.init?.body).toBe(
      JSON.stringify({ weights: { 'x1-y': -20 }, biases: { y: 10 } }),
    );

    const abandonMock = makeMockFetch(200, { abandoned: true });
    const abandonClient = new ApiClient({ fetchFn: abandonMock.fetchFn });
    expect(await abandonClient.abandonRun()).toBe(true);

    const logoutMock = makeMockFetch(200, { ok: true });
    const logoutClient = new ApiClient({ fetchFn: logoutMock.fetchFn });
    await logoutClient.logout();
    expect(logoutMock.calls[0]?.url).toBe('/api/auth/logout');
    expect(logoutMock.calls[0]?.init?.method).toBe('POST');

    const delMock = makeMockFetch(200, { ok: true });
    const delClient = new ApiClient({ fetchFn: delMock.fetchFn });
    await delClient.deleteAccount();
    expect(delMock.calls[0]?.url).toBe('/api/me');
    expect(delMock.calls[0]?.init?.method).toBe('DELETE');
  });

  it('fetches paginated leaderboards with encoded query params', async () => {
    const lbMock = makeMockFetch(200, {
      level_id: 'not',
      entries: [],
      total_players: 0,
      my_rank: null,
    });
    const client = new ApiClient({ fetchFn: lbMock.fetchFn });
    const page = await client.getLeaderboard('not', 10, 20);
    expect(page.total_players).toBe(0);
    expect(lbMock.calls[0]?.url).toBe(
      '/api/levels/not/leaderboard?limit=10&offset=20',
    );
  });

  it('raises ApiError with status and detail on non-2xx responses', async () => {
    const jsonErr = makeMockFetch(409, { detail: 'Run has expired.' });
    const c1 = new ApiClient({ fetchFn: jsonErr.fetchFn });
    await expect(c1.submitRun('r-1', {}, {})).rejects.toMatchObject({
      name: 'ApiError',
      status: 409,
      detail: 'Run has expired.',
    });

    const textErr = makeMockFetch(500, 'Internal Server Error', false);
    const c2 = new ApiClient({ fetchFn: textErr.fetchFn });
    await expect(c2.getMe()).rejects.toBeInstanceOf(ApiError);
  });
});
