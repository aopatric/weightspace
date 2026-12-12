import { describe, expect, it } from 'vitest';

import { ApiError } from '../src/api';
import type { FetchLike } from '../src/api';
import { DemoApiClient } from '../src/demo-api';
import type { DemoApi } from '../src/demo-api';
import { describeError, initDemoPanel, isDemoEnabled } from '../src/ui/demo';

interface RecordedCall {
  url: string;
  init: RequestInit | undefined;
}

function makeMockFetch(
  status: number,
  body: unknown,
): { fetchFn: FetchLike; calls: RecordedCall[] } {
  const calls: RecordedCall[] = [];
  const fetchFn: FetchLike = (url, init) => {
    calls.push({ url, init });
    return Promise.resolve(
      new Response(JSON.stringify(body), {
        status,
        headers: { 'Content-Type': 'application/json' },
      }),
    );
  };
  return { fetchFn, calls };
}

function headerOf(call: RecordedCall | undefined, name: string): string | null {
  return new Headers(call?.init?.headers).get(name);
}

describe('DemoApiClient', () => {
  it('sends JSON content type and X-Demo-Request on every POST', async () => {
    const mock = makeMockFetch(200, { ok: true });
    const client = new DemoApiClient({ fetchFn: mock.fetchFn });

    await client.seedUsers(3);
    await client.seedScores(40);
    await client.reset();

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
