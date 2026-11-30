/**
 * real paginated leaderboard panel backed by GET /api/levels/{id}/leaderboard.
 */

import type { ApiClient, UserProfile } from '../api';
import type { Level } from '../levels';
import { escHtml, fmtTimer, fmtTimestamp } from './format';

const PAGE_SIZE = 10;

/** controller for the leaderboard panel. */
export interface LeaderboardController {
  open: (levelIndex: number) => Promise<void>;
  refresh: () => Promise<void>;
}

/**
 * wires the leaderboard DOM elements to the backend API.
 *
 * @param api typed ApiClient instance.
 * @param allLevels ordered list of all static puzzle levels.
 * @param getCurrentUser accessor returning the signed-in user or null.
 * @returns LeaderboardController with open() and refresh() methods.
 */
export function createLeaderboard(
  api: ApiClient,
  allLevels: readonly Level[],
  getCurrentUser: () => UserProfile | null,
  isSolved: (levelId: string) => boolean,
): LeaderboardController {
  const catSelect = document.getElementById('boardcat') as HTMLSelectElement;
  const gridEl = document.getElementById('boardgrid') as HTMLElement;
  const levelTitle = document.getElementById('boardlevel') as HTMLElement;
  const myRankEl = document.getElementById('myrank') as HTMLElement;
  const bodyEl = document.getElementById('boardbody') as HTMLElement;
  const pagerEl = document.getElementById('pager') as HTMLElement;
  const pgInfo = document.getElementById('pginfo') as HTMLElement;
  const pgPrev = document.getElementById('pgprev') as HTMLButtonElement;
  const pgNext = document.getElementById('pgnext') as HTMLButtonElement;
  const pgTop = document.getElementById('pgtop') as HTMLButtonElement;
  const pgMe = document.getElementById('pgme') as HTMLButtonElement;

  let boardLevelIdx = 0;
  let boardPage = 0;
  let currentMyRank: number | null = null;
  let requestSeq = 0;

  const categories = [...new Set(allLevels.map((lvl) => lvl.category))];

  function renderHeader(): void {
    const active = allLevels[boardLevelIdx];
    if (!active) {
      return;
    }
    catSelect.innerHTML = categories
      .map(
        (cat) =>
          `<option${cat === active.category ? ' selected' : ''}>${escHtml(cat)}</option>`,
      )
      .join('');

    gridEl.innerHTML = allLevels
      .map((lvl, idx) =>
        lvl.category !== active.category
          ? ''
          : `<button class="tile${
              isSolved(lvl.id) ? ' solved' : ''
            }" type="button" data-k="${idx}" aria-current="${
              idx === boardLevelIdx
            }" aria-label="Leaderboard for level ${idx + 1}: ${escHtml(
              lvl.name,
            )}"><span class="num">${idx + 1}</span><span class="nm">${escHtml(
              lvl.name,
            )}</span></button>`,
      )
      .join('');

    levelTitle.textContent = `Level ${boardLevelIdx + 1}: ${active.name}`;
  }

  async function refresh(): Promise<void> {
    const active = allLevels[boardLevelIdx];
    if (!active) {
      return;
    }
    renderHeader();
    const seq = ++requestSeq;
    bodyEl.innerHTML =
      '<tr><td colspan="7" class="empty">Loading leaderboard…</td></tr>';

    try {
      const data = await api.getLeaderboard(
        active.id,
        PAGE_SIZE,
        boardPage * PAGE_SIZE,
      );
      if (seq !== requestSeq) {
        return;
      }

      const me = getCurrentUser();
      const total = data.total_players;
      const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
      if (boardPage >= pages) {
        boardPage = pages - 1;
        await refresh();
        return;
      }

      currentMyRank = data.my_rank;
      if (data.my_rank !== null) {
        myRankEl.innerHTML = `you're rank <b>${data.my_rank}</b> of ${total}`;
      } else if (total > 0) {
        myRankEl.textContent = `${total} player${total === 1 ? '' : 's'}`;
      } else {
        myRankEl.textContent = '';
      }

      pagerEl.hidden = pages <= 1;
      pgInfo.textContent = `page ${boardPage + 1} of ${pages}`;
      pgPrev.disabled = boardPage === 0;
      pgNext.disabled = boardPage >= pages - 1;
      pgTop.hidden = boardPage === 0;
      pgMe.hidden = !(
        data.my_rank !== null &&
        Math.floor((data.my_rank - 1) / PAGE_SIZE) !== boardPage
      );

      if (data.entries.length === 0) {
        bodyEl.innerHTML = `<tr><td colspan="7" class="empty">No runs on ${escHtml(
          active.name,
        )} yet. Finish a run while signed in and it shows up here.</td></tr>`;
        return;
      }

      bodyEl.innerHTML = data.entries
        .map((entry) => {
          const isMine = me !== null && entry.user_id === me.user_id;
          const marginPct =
            entry.margin_bonus > 0 && active.bestMarginUnits !== null
              ? `${Math.round(
                  Math.min(
                    1,
                    entry.worst_margin_units / active.bestMarginUnits,
                  ) * 100,
                )}%`
              : '–';
          return (
            `<tr class="${isMine ? 'mine' : ''}">` +
            `<td>${entry.rank}</td>` +
            `<td class="pl">${escHtml(entry.display_name)}${
              isMine ? '<span class="you">you</span>' : ''
            }</td>` +
            `<td>${entry.score.toLocaleString()}</td>` +
            `<td>${entry.rows_correct}/${entry.total_rows}</td>` +
            `<td>${marginPct}</td>` +
            `<td>${fmtTimer(entry.seconds_left)}</td>` +
            `<td class="when">${fmtTimestamp(entry.submitted_at)}</td>` +
            `</tr>`
          );
        })
        .join('');
    } catch {
      if (seq !== requestSeq) {
        return;
      }
      bodyEl.innerHTML =
        '<tr><td colspan="7" class="empty">Could not load leaderboard. Is the server running?</td></tr>';
    }
  }

  gridEl.addEventListener('click', (ev) => {
    const btn = (ev.target as Element).closest<HTMLButtonElement>('button');
    if (!btn || btn.dataset.k === undefined) {
      return;
    }
    boardLevelIdx = Number(btn.dataset.k);
    boardPage = 0;
    void refresh();
  });

  catSelect.addEventListener('change', () => {
    const nextIdx = allLevels.findIndex(
      (lvl) => lvl.category === catSelect.value,
    );
    if (nextIdx >= 0) {
      boardLevelIdx = nextIdx;
      boardPage = 0;
      void refresh();
    }
  });

  pgPrev.addEventListener('click', () => {
    if (boardPage > 0) {
      boardPage -= 1;
      void refresh();
    }
  });

  pgNext.addEventListener('click', () => {
    boardPage += 1;
    void refresh();
  });

  pgTop.addEventListener('click', () => {
    boardPage = 0;
    void refresh();
  });

  pgMe.addEventListener('click', () => {
    if (currentMyRank === null) {
      return;
    }
    boardPage = Math.floor((currentMyRank - 1) / PAGE_SIZE);
    void refresh().then(() => {
      const row = bodyEl.querySelector('tr.mine');
      row?.scrollIntoView({ block: 'nearest' });
    });
  });

  return {
    open: async (levelIndex: number): Promise<void> => {
      boardLevelIdx = levelIndex;
      boardPage = 0;
      await refresh();
    },
    refresh,
  };
}
