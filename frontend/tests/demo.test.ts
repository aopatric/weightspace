import { describe, expect, it } from 'vitest';

import { ApiError } from '../src/api';
import type { FetchLike } from '../src/api';
import { DemoApiClient, DemoResponseError } from '../src/demo-api';
import type { DemoApi } from '../src/demo-api';
import {
  describeError,
  describeReset,
  describeScores,
  describeUsers,
  initDemoPanel,
  isDemoEnabled,
} from '../src/ui/demo';

interface RecordedCall {
  url: string;
  init: RequestInit | undefined;
}

function makeMockFetch(
  status: number,
  ...bodies: unknown[]
): { fetchFn: FetchLike; calls: RecordedCall[] } {
  const calls: RecordedCall[] = [];
  const fetchFn: FetchLike = (url, init) => {
    const body = bodies[Math.min(calls.length, bodies.length - 1)];
    calls.push({ url, init });
    return Promise.resolve(
      new Response(typeof body === 'string' ? body : JSON.stringify(body), {
        status,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
  };
  return { fetchFn, calls };
}

const USERS_BODY = {
  created: 2,
  users: [
    { user_id: 7, display_name: 'Demo Ada' },
    { user_id: 8, display_name: 'Demo Bob' },
  ],
};
const SCORES_BODY = { created: 100, solved: 12 };
const RESET_BODY = { deleted: 5 };

function headerOf(call: RecordedCall | undefined, name: string): string | null {
  return new Headers(call?.init?.headers).get(name);
}

describe('DemoApiClient', () => {
  it('sends JSON content type and X-Demo-Request on every POST', async () => {
    const mock = makeMockFetch(200, USERS_BODY, SCORES_BODY, RESET_BODY);
    const client = new DemoApiClient({ fetchFn: mock.fetchFn });

    expect(await client.seedUsers(3)).toEqual(USERS_BODY);
    expect(await client.seedScores(40)).toEqual(SCORES_BODY);
    expect(await client.reset()).toEqual(RESET_BODY);

    expect(mock.calls.map((c) => c.url)).toEqual([
      '/api/demo/users',
      '/api/demo/scores',
      '/api/demo/reset',
    ]);
    for (const call of mock.calls) {
      expect(call.init?.method).toBe('POST');
      expect(call.init?.credentials).toBe('same-origin');
      expect(headerOf(call, 'Content-Type')).toBe('application/json');
      expect(headerOf(call, 'X-Demo-Request')).toBe('1');
    }
    expect(JSON.parse(mock.calls[0]?.init?.body as string)).toEqual({
      count: 3,
    });
    expect(JSON.parse(mock.calls[1]?.init?.body as string)).toEqual({
      runs: 40,
    });
  });

  it('GETs status and raises ApiError with detail on failure', async () => {
    const ok = makeMockFetch(200, { enabled: true });
    const status = await new DemoApiClient({
      baseUrl: 'http://localhost:8000/',
      fetchFn: ok.fetchFn,
    }).getStatus();
    expect(status).toEqual({ enabled: true });
    expect(ok.calls[0]?.url).toBe('http://localhost:8000/api/demo/status');
    expect(ok.calls[0]?.init?.method).toBe('GET');

    const conflict = makeMockFetch(409, { detail: 'no demo users yet' });
    const err = await new DemoApiClient({ fetchFn: conflict.fetchFn })
      .seedScores(5)
      .catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect((err as ApiError).status).toBe(409);
    expect(describeError(err)).toBe('Error 409: no demo users yet');
  });

  it('rejects malformed 2xx bodies with DemoResponseError', async () => {
    async function fails(
      call: (c: DemoApiClient) => Promise<unknown>,
      body: unknown,
    ): Promise<void> {
      const client = new DemoApiClient({
        fetchFn: makeMockFetch(200, body).fetchFn,
      });
      const err = await call(client).catch((e: unknown) => e);
      expect(err).toBeInstanceOf(DemoResponseError);
      expect(describeError(err)).toBe('Unexpected response from the server.');
    }
    const users = (c: DemoApiClient) => c.seedUsers(1);
    const scores = (c: DemoApiClient) => c.seedScores(1);
    const reset = (c: DemoApiClient) => c.reset();
    const status = (c: DemoApiClient) => c.getStatus();

    await fails(users, { ok: true });
    await fails(users, { created: 1 });
    await fails(users, { created: '1', users: [] });
    await fails(users, { created: 1, users: [{ user_id: 1 }] });
    await fails(users, {
      created: 1,
      users: [{ user_id: '1', display_name: 'x' }],
    });
    await fails(users, null);
    await fails(scores, { created: 10 });
    await fails(scores, { created: 10, solved: 11 });
    await fails(scores, { created: -1, solved: 0 });
    await fails(scores, { created: 1.5, solved: 0 });
    await fails(reset, {});
    await fails(reset, { deleted: '5' });
    await fails(reset, 'not json');
    await fails(status, { enabled: false });
    await fails(status, [true]);
  });
});

describe('demo result text', () => {
  it('summarises each response in one line', () => {
    expect(describeUsers({ created: 5, users: [] })).toBe(
      'Created 5 demo users',
    );
    expect(describeUsers({ created: 1, users: [] })).toBe(
      'Created 1 demo user',
    );
    expect(describeScores({ created: 100, solved: 12 })).toBe(
      'Created 100 runs (12 solved)',
    );
    expect(describeScores({ created: 1, solved: 0 })).toBe(
      'Created 1 run (0 solved)',
    );
    expect(describeReset({ deleted: 5 })).toBe('Deleted 5 demo users');
    expect(describeReset({ deleted: 0 })).toBe('Deleted 0 demo users');
  });
});

describe('demo panel gate', () => {
  async function gate(status: number, body: unknown): Promise<number> {
    const client = new DemoApiClient({
      fetchFn: makeMockFetch(status, body).fetchFn,
    });
    let renders = 0;
    await initDemoPanel(client, () => {
      renders += 1;
    });
    return renders;
  }

  it('renders only on 200 with enabled: true', async () => {
    expect(await gate(200, { enabled: true })).toBe(1);
  });

  it('stays hidden on 404, enabled: false, odd bodies and errors', async () => {
    expect(await gate(404, { detail: 'Not Found' })).toBe(0);
    expect(await gate(200, { enabled: false })).toBe(0);
    expect(await gate(200, { enabled: 'true' })).toBe(0);
    expect(await gate(500, {})).toBe(0);

    const failing: DemoApi = {
      getStatus: () => Promise.reject(new TypeError('network down')),
      seedUsers: () => Promise.reject(new Error('unused')),
      seedScores: () => Promise.reject(new Error('unused')),
      reset: () => Promise.reject(new Error('unused')),
    };
    expect(await isDemoEnabled(failing)).toBe(false);
  });
});
