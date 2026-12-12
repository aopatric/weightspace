/**
 * demo tools panel (seed users, seed scores, reset) for the local staging
 * image. Loaded only from the __DEMO_BUILD__ branch in main.ts and rendered
 * only after GET /api/demo/status returns 200 with enabled: true.
 */

import { ApiError } from '../api';
import { DemoApiClient, DemoResponseError } from '../demo-api';
import type {
  DemoApi,
  DemoResetResponse,
  DemoScoresResponse,
  DemoUsersResponse,
} from '../demo-api';

/** true only when status answers 200 with enabled: true; false otherwise. */
export async function isDemoEnabled(client: DemoApi): Promise<boolean> {
  try {
    const status = await client.getStatus();
    return status.enabled === true;
  } catch {
    return false;
  }
}

/**
 * checks the server gate and calls render only when demo mode is on.
 *
 * @returns whether the panel was rendered.
 */
export async function initDemoPanel(
  client: DemoApi,
  render: () => void,
): Promise<boolean> {
  const enabled = await isDemoEnabled(client);
  if (enabled) {
    render();
  }
  return enabled;
}

/** formats a failed demo call for display (text only). */
export function describeError(err: unknown): string {
  if (err instanceof ApiError) {
    return `Error ${err.status}: ${err.detail}`;
  }
  if (err instanceof DemoResponseError) {
    return 'Unexpected response from the server.';
  }
  return 'Request failed. Is the server running?';
}

function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}

/** e.g. "Created 5 demo users". */
export function describeUsers(r: DemoUsersResponse): string {
  return `Created ${plural(r.created, 'demo user', 'demo users')}`;
}

/** e.g. "Created 100 runs (12 solved)". */
export function describeScores(r: DemoScoresResponse): string {
  return `Created ${plural(r.created, 'run', 'runs')} (${r.solved} solved)`;
}

/** e.g. "Deleted 5 demo users". */
export function describeReset(r: DemoResetResponse): string {
  return `Deleted ${plural(r.deleted, 'demo user', 'demo users')}`;
}

function clampInt(raw: string, min: number, max: number, def: number): number {
  const n = Number.parseInt(raw, 10);
  if (!Number.isFinite(n)) {
    return def;
  }
  return Math.min(max, Math.max(min, n));
}

function numberField(
  label: string,
  min: number,
  max: number,
  value: number,
): { wrap: HTMLLabelElement; input: HTMLInputElement } {
  const wrap = document.createElement('label');
  wrap.style.display = 'flex';
  wrap.style.gap = '6px';
  wrap.style.alignItems = 'center';
  const text = document.createElement('span');
  text.textContent = label;
  const input = document.createElement('input');
  input.type = 'number';
  input.min = String(min);
  input.max = String(max);
  input.value = String(value);
  input.style.width = '5em';
  wrap.append(text, input);
  return { wrap, input };
}

function renderPanel(client: DemoApi, parent: HTMLElement): void {
  const panel = document.createElement('aside');
  panel.className = 'demopanel';
  panel.setAttribute('aria-label', 'Demo tools');
  Object.assign(panel.style, {
    position: 'fixed',
    right: '12px',
    bottom: '12px',
    zIndex: '1000',
    maxWidth: '320px',
    padding: '10px 12px',
    border: '1px solid var(--line)',
    borderRadius: '6px',
    background: 'var(--bg)',
    color: 'var(--fg)',
    font: '13px/1.4 system-ui, sans-serif',
    display: 'flex',
    flexDirection: 'column',
    gap: '8px',
  });

  const title = document.createElement('strong');
  title.textContent = 'Demo tools (local staging)';

  const users = numberField('Users', 1, 50, 5);
  const usersBtn = document.createElement('button');
  usersBtn.type = 'button';
  usersBtn.textContent = 'Seed users';
  const usersRow = document.createElement('div');
  usersRow.style.display = 'flex';
  usersRow.style.gap = '8px';
  usersRow.append(users.wrap, usersBtn);

  const runs = numberField('Runs', 1, 500, 50);
  const runsBtn = document.createElement('button');
  runsBtn.type = 'button';
  runsBtn.textContent = 'Seed scores';
  const runsRow = document.createElement('div');
  runsRow.style.display = 'flex';
  runsRow.style.gap = '8px';
  runsRow.append(runs.wrap, runsBtn);

  const resetBtn = document.createElement('button');
  resetBtn.type = 'button';
  resetBtn.textContent = 'Reset demo data';

  const output = document.createElement('pre');
  output.setAttribute('aria-live', 'polite');
  Object.assign(output.style, {
    margin: '0',
    maxHeight: '160px',
    overflow: 'auto',
    whiteSpace: 'pre-wrap',
    wordBreak: 'break-word',
  });

  const buttons = [usersBtn, runsBtn, resetBtn];

  async function run<T>(
    label: string,
    call: () => Promise<T>,
    describe: (result: T) => string,
  ): Promise<void> {
    for (const btn of buttons) {
      btn.disabled = true;
    }
    output.textContent = `${label}…`;
    try {
      const result = await call();
      output.textContent = describe(result);
    } catch (err) {
      output.textContent = `${label}: ${describeError(err)}`;
    } finally {
      for (const btn of buttons) {
        btn.disabled = false;
      }
    }
  }

  usersBtn.addEventListener('click', () => {
    const count = clampInt(users.input.value, 1, 50, 5);
    users.input.value = String(count);
    void run('Seed users', () => client.seedUsers(count), describeUsers);
  });
  runsBtn.addEventListener('click', () => {
    const n = clampInt(runs.input.value, 1, 500, 50);
    runs.input.value = String(n);
    void run('Seed scores', () => client.seedScores(n), describeScores);
  });
  resetBtn.addEventListener('click', () => {
    void run('Reset', () => client.reset(), describeReset);
  });

  panel.append(title, usersRow, runsRow, resetBtn, output);
  parent.appendChild(panel);
}

/** mounts the demo panel into parent once the server confirms demo mode. */
export function mountDemoPanel(
  client: DemoApi = new DemoApiClient(),
  parent: HTMLElement = document.body,
): Promise<boolean> {
  return initDemoPanel(client, () => renderPanel(client, parent));
}
