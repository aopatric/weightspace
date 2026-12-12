/**
 * main entry point wiring the weightspace UI to engine.ts and api.ts.
 */

import { ApiClient, ApiError } from './api';
import type { SubmitRunResponse, UserProfile } from './api';
import { evaluate } from './engine';
import type { EvalResult } from './engine';
import { loadLevels, UNIT_SINGLE_LAYER, zeroWeights } from './levels';
import type { Level } from './levels';
import { escHtml, fmtTimer, pickSplashLabel } from './ui/format';
import { createLeaderboard } from './ui/leaderboard';
import { mountNetwork } from './ui/network';
import type { NetworkParams, NetworkView } from './ui/network';
import { mountPlot, plotCaption } from './ui/plot';
import type { PlotView } from './ui/plot';

type RunPhase = 'ready' | 'running' | 'done';

interface FinalSummary {
  score: number;
  rowsCorrect: number;
  totalRows: number;
  worstMarginUnits: number;
  marginBonus: number;
  secondsLeft: number;
  saved: boolean;
  timeout: boolean;
  myRank: number | null;
  splashLabel: string | null;
  errorMsg: string | null;
}

interface LevelState {
  params: NetworkParams;
  phase: RunPhase;
  runId: string | null;
  expiresAtMs: number | null;
  final: FinalSummary | null;
}

function getEl<T extends HTMLElement>(id: string): T {
  const el = document.getElementById(id);
  if (!el) {
    throw new Error(`Missing required DOM element #${id}.`);
  }
  return el as T;
}

function launchConfetti(anchor: HTMLElement | null): void {
  if (!anchor || matchMedia('(prefers-reduced-motion: reduce)').matches) {
    return;
  }
  const rect = anchor.getBoundingClientRect();
  const cx = rect.left + rect.width / 2;
  const cy = rect.top + rect.height / 2;
  const styles = getComputedStyle(document.documentElement);
  const colors = ['--pos', '--neg', '--accent', '--splash'].map((tok) =>
    styles.getPropertyValue(tok).trim(),
  );

  for (let k = 0; k < 28; k += 1) {
    const dot = document.createElement('div');
    dot.className = 'confetti';
    dot.style.left = `${cx}px`;
    dot.style.top = `${cy}px`;
    dot.style.background = colors[k % colors.length] ?? '#7a4e2d';
    document.body.appendChild(dot);
    const angle = Math.random() * Math.PI * 2;
    const dist = 40 + Math.random() * 60;
    const dx = Math.cos(angle) * dist;
    const dy = Math.sin(angle) * dist - 20;
    dot.animate(
      [
        { transform: 'translate(-50%, -50%) rotate(0deg)', opacity: 1 },
        {
          transform: `translate(${dx}px, ${dy + 40}px) rotate(${
            360 + Math.random() * 360
          }deg)`,
          opacity: 0,
        },
      ],
      {
        duration: 800 + Math.random() * 400,
        easing: 'cubic-bezier(.2,.7,.4,1)',
      },
    ).onfinish = () => dot.remove();
  }
}

function bootstrap(): void {
  const api = new ApiClient();
  const allLevels = loadLevels();
  const states: LevelState[] = allLevels.map((lvl) => ({
    params: zeroWeights(lvl),
    phase: 'ready',
    runId: null,
    expiresAtMs: null,
    final: null,
  }));

  const solvedIds = new Set<string>();
  const bestScores = new Map<string, number>();
  let currentUser: UserProfile | null = null;
  let currentIdx = 0;
  let restoredFromSession = false;
  try {
    const savedIdx = sessionStorage.getItem('ws_return_level');
    if (savedIdx !== null) {
      sessionStorage.removeItem('ws_return_level');
      const parsed = Number.parseInt(savedIdx, 10);
      if (
        Number.isInteger(parsed) &&
        parsed >= 0 &&
        parsed < allLevels.length
      ) {
        currentIdx = parsed;
        restoredFromSession = true;
      }
    }
  } catch {
    // ignore storage errors in restricted browser contexts.
  }
  let hashMatched = false;
  if (!restoredFromSession && window.location.hash.length > 1) {
    const slug = decodeURIComponent(window.location.hash.slice(1));
    const found = allLevels.findIndex((lvl) => lvl.id === slug);
    if (found >= 0) {
      currentIdx = found;
      hashMatched = true;
    }
  }
  const hasDirectTarget = restoredFromSession || hashMatched;
  let activeRow: number | null = null;
  let pinnedRow: number | null = null;
  let submitting = false;
  let currentEval: EvalResult | null = null;
  let netView: NetworkView | null = null;
  let plotView: PlotView | null = null;
  let resetTimer: number | null = null;
  let deleteTimer: number | null = null;

  const listEl = getEl<HTMLElement>('list');
  const homeGridEl = getEl<HTMLElement>('homegrid');
  const puzzleEl = getEl<HTMLElement>('puzzle');
  const homePanel = getEl<HTMLElement>('homepanel');
  const helpPanel = getEl<HTMLElement>('helppanel');
  const boardPanel = getEl<HTMLElement>('boardpanel');
  const levelsBtn = getEl<HTMLButtonElement>('levels');
  const prevBtn = getEl<HTMLButtonElement>('prev');
  const nextBtn = getEl<HTMLButtonElement>('next');
  const userBtn = getEl<HTMLButtonElement>('user');
  const unameEl = getEl<HTMLElement>('uname');
  const accountMenu = getEl<HTMLElement>('accountmenu');
  const accountLabel = getEl<HTMLElement>('accountlabel');
  const logoutBtn = getEl<HTMLButtonElement>('logoutbtn');
  const deleteAccountBtn = getEl<HTMLButtonElement>('deleteaccountbtn');

  const leaderboard = createLeaderboard(
    api,
    allLevels,
    () => currentUser,
    (levelId) => solvedIds.has(levelId),
  );

  function activeLevel(): Level {
    const lvl = allLevels[currentIdx];
    if (!lvl) {
      throw new Error(`Invalid level index ${currentIdx}.`);
    }
    return lvl;
  }

  function activeState(): LevelState {
    const st = states[currentIdx];
    if (!st) {
      throw new Error(`Invalid level state index ${currentIdx}.`);
    }
    return st;
  }

  function secondsRemaining(lvl: Level, st: LevelState): number {
    if (st.phase === 'ready') {
      return lvl.timeLimit;
    }
    if (st.phase === 'done' && st.final) {
      return st.final.secondsLeft;
    }
    if (st.expiresAtMs === null) {
      return lvl.timeLimit;
    }
    const diff = Math.floor((st.expiresAtMs - Date.now()) / 1000);
    return Math.max(0, Math.min(lvl.timeLimit, diff));
  }

  function redirectToGitHubLogin(): void {
    try {
      sessionStorage.setItem('ws_return_level', String(currentIdx));
    } catch {
      // ignore storage errors.
    }
    window.location.assign(api.githubLoginUrl());
  }

  function closeList(): void {
    listEl.hidden = true;
    levelsBtn.setAttribute('aria-expanded', 'false');
  }

  function closeAccountMenu(): void {
    accountMenu.hidden = true;
    userBtn.setAttribute('aria-expanded', 'false');
    deleteAccountBtn.classList.remove('armed');
    deleteAccountBtn.textContent = 'Delete account';
  }

  function showOnly(panel: 'puzzle' | 'home' | 'help' | 'board'): void {
    puzzleEl.hidden = panel !== 'puzzle';
    homePanel.hidden = panel !== 'home';
    helpPanel.hidden = panel !== 'help';
    boardPanel.hidden = panel !== 'board';
    if (panel !== 'puzzle') {
      closeList();
    }
  }

  function renderAccount(): void {
    if (currentUser) {
      unameEl.textContent = currentUser.display_name;
      accountLabel.textContent = `Signed in as ${currentUser.display_name}`;
      userBtn.setAttribute(
        'aria-label',
        `Account: ${currentUser.display_name}`,
      );
    } else {
      unameEl.textContent = 'Sign in';
      userBtn.setAttribute('aria-label', 'Sign in with GitHub');
      closeAccountMenu();
    }
  }

  function renderLevelLists(): void {
    const categories = [...new Set(allLevels.map((lvl) => lvl.category))];
    const html = categories
      .map((cat) => {
        const indices = allLevels
          .map((_, idx) => idx)
          .filter((idx) => allLevels[idx]?.category === cat);
        const first = (indices[0] ?? 0) + 1;
        const last = (indices[indices.length - 1] ?? 0) + 1;
        const range =
          indices.length > 1 ? `levels ${first}–${last}` : `level ${first}`;
        const tiles = indices
          .map((idx) => {
            const lvl = allLevels[idx];
            if (!lvl) {
              return '';
            }
            const solved = solvedIds.has(lvl.id) ? ' solved' : '';
            return (
              `<button class="tile${solved}" type="button" data-k="${idx}" ` +
              `aria-current="${idx === currentIdx}" ` +
              `aria-label="Level ${idx + 1}: ${escHtml(lvl.name)}">` +
              `<span class="num">${idx + 1}</span>` +
              `<span class="nm">${escHtml(lvl.name)}</span></button>`
            );
          })
          .join('');
        return `<div class="sec"><h3>${escHtml(cat)}<span>${range}</span></h3><div class="grid">${tiles}</div></div>`;
      })
      .join('');
    listEl.innerHTML = html;
    homeGridEl.innerHTML = html;
  }

  function renderScore(): void {
    const timerEl = document.getElementById('timer');
    if (!timerEl || !currentEval) {
      return;
    }
    const lvl = activeLevel();
    const st = activeState();
    const left = secondsRemaining(lvl, st);
    const liveEval =
      st.phase === 'running'
        ? evaluate(lvl, st.params.weights, st.params.biases, left)
        : currentEval;

    const startBtn = getEl<HTMLButtonElement>('start');
    const submitBtn = getEl<HTMLButtonElement>('submit');
    const nextLvlBtn = getEl<HTMLButtonElement>('nextlvl');
    const resetBtn = getEl<HTMLButtonElement>('reset');
    const scoreEl = getEl<HTMLElement>('score');
    const breakdownEl = getEl<HTMLElement>('breakdown');
    const marginEl = getEl<HTMLElement>('marginline');
    const statusEl = getEl<HTMLElement>('status');
    const splashEl = getEl<HTMLElement>('splash');

    timerEl.textContent = fmtTimer(left);
    timerEl.classList.toggle('low', left <= 10 && st.phase === 'running');
    startBtn.hidden = st.phase !== 'ready';
    puzzleEl.classList.toggle('ready', st.phase === 'ready');
    puzzleEl.classList.toggle('done', st.phase === 'done');
    nextLvlBtn.hidden = !(
      st.phase === 'done' && currentIdx < allLevels.length - 1
    );

    const hasBonus = lvl.bestMarginUnits !== null;
    if (st.phase === 'ready') {
      const personalBest = bestScores.get(lvl.id);
      scoreEl.textContent = '—';
      breakdownEl.textContent = `${lvl.targets.length} rows × 1000 + ${
        hasBonus ? 'margin bonus + ' : ''
      }seconds left`;
      marginEl.textContent =
        personalBest !== undefined
          ? `your best: ${personalBest.toLocaleString()}`
          : '';
      submitBtn.hidden = true;
      resetBtn.hidden = true;
      splashEl.hidden = true;
      const msg = currentUser
        ? 'Press Start to see the network. The clock starts when you do.'
        : 'Practice mode (guest). Press Start to try this level, or <button class="linkbtn" type="button" data-signin>Sign in with GitHub</button> to play ranked runs.';
      if (statusEl.dataset.msg !== msg) {
        statusEl.dataset.msg = msg;
        statusEl.innerHTML = msg;
      }
      return;
    }

    const displayScore =
      st.phase === 'done' && st.final ? st.final.score : liveEval.score;
    const displayCorrect =
      st.phase === 'done' && st.final
        ? st.final.rowsCorrect
        : liveEval.rowsCorrect;
    const displayTotal = lvl.targets.length;
    const displayBonus =
      st.phase === 'done' && st.final
        ? st.final.marginBonus
        : liveEval.marginBonus;
    const displayWorstUnits =
      st.phase === 'done' && st.final
        ? st.final.worstMarginUnits
        : liveEval.worstMarginUnits;

    scoreEl.textContent = displayScore.toLocaleString();
    breakdownEl.textContent = hasBonus
      ? `${displayCorrect}/${displayTotal} rows × 1000 + ${displayBonus.toLocaleString()} bonus + ${left} s`
      : `${displayCorrect}/${displayTotal} rows × 1000 + ${left} s`;

    if (lvl.bestMarginUnits === null) {
      marginEl.textContent = 'no margin bonus on this level';
    } else if (displayCorrect === displayTotal) {
      const pct = Math.round(
        Math.min(1, displayWorstUnits / lvl.bestMarginUnits) * 100,
      );
      const worstFloat = displayWorstUnits * lvl.outputUnit;
      const bestFloat = lvl.bestMarginUnits * lvl.outputUnit;
      marginEl.textContent = `margin ${worstFloat.toFixed(
        2,
      )} of best ${bestFloat.toFixed(2)} (${pct}%)`;
    } else {
      marginEl.textContent = 'margin bonus unlocks when every row is right';
    }

    submitBtn.hidden = false;
    submitBtn.disabled = submitting;
    resetBtn.hidden = st.phase !== 'running';

    if (st.phase === 'done') {
      submitBtn.textContent = 'Retry';
      const label = st.final?.splashLabel ?? null;
      splashEl.hidden = label === null;
      if (label !== null) {
        splashEl.textContent = label;
      }

      const finalMsg = st.final?.errorMsg
        ? escHtml(st.final.errorMsg)
        : st.final?.saved
          ? `${st.final.timeout ? "Time's up." : 'Submitted.'}${
              st.final.myRank !== null ? ` Rank #${st.final.myRank}.` : ''
            } <button class="linkbtn" type="button" id="seeboard">View leaderboard</button>`
          : `${
              st.final?.timeout ? "Time's up." : 'Practice run complete.'
            } <button class="linkbtn" type="button" data-signin>Sign in with GitHub</button> to play ranked runs.`;

      if (statusEl.dataset.msg !== finalMsg) {
        statusEl.dataset.msg = finalMsg;
        statusEl.innerHTML = finalMsg;
        const seeBtn = document.getElementById('seeboard');
        seeBtn?.addEventListener('click', () => {
          showOnly('board');
          void leaderboard.open(currentIdx);
        });
      }
      return;
    }

    splashEl.hidden = true;
    submitBtn.textContent = submitting
      ? 'Submitting…'
      : currentUser
        ? 'Submit'
        : 'Finish practice';
    const runMsg = currentUser
      ? ''
      : 'Practice mode (guest) — scores are not saved. <button class="linkbtn" type="button" data-signin>Sign in with GitHub</button> to play ranked runs.';
    if (statusEl.dataset.msg !== runMsg) {
      statusEl.dataset.msg = runMsg;
      statusEl.innerHTML = runMsg;
    }
  }

  function showActiveRow(): void {
    const ttEl = document.getElementById('tt');
    if (ttEl) {
      ttEl.querySelectorAll('tr').forEach((tr) => {
        const r = Number((tr as HTMLElement).dataset.r);
        tr.classList.toggle('active', r === activeRow);
      });
    }
    if (currentEval) {
      netView?.showRow(activeRow, currentEval);
      plotView?.draw(activeRow, currentEval);
    }
  }

  function updatePuzzle(): void {
    const lvl = activeLevel();
    const st = activeState();
    const left = secondsRemaining(lvl, st);
    currentEval = evaluate(lvl, st.params.weights, st.params.biases, left);

    netView?.updateWeights(currentEval);

    const hiddenNames = lvl.hasHidden ? (lvl.names[1] ?? []) : [];
    const ttEl = document.getElementById('tt');
    if (ttEl) {
      ttEl.innerHTML = lvl.inputs
        .map((inRow, rowIdx) => {
          const target = lvl.targets[rowIdx] ?? 0;
          const pred = currentEval?.predictions[rowIdx] ?? 0;
          const outVal =
            (currentEval?.outputsUnits[rowIdx] ?? 0) * lvl.outputUnit;
          const ok = pred === target;
          const zRow = currentEval?.hiddenZUnits?.[rowIdx] ?? [];
          const aRow = currentEval?.hiddenAUnits?.[rowIdx] ?? [];
          const hidCells = hiddenNames
            .map((_, hIdx) => {
              const z = (zRow[hIdx] ?? 0) * UNIT_SINGLE_LAYER;
              const a = (aRow[hIdx] ?? 0) * UNIT_SINGLE_LAYER;
              return `<td class="${z < 0 ? 'clamped' : ''}"><span class="zv">${z.toFixed(
                2,
              )}</span> → <b class="hv">${a.toFixed(2)}</b></td>`;
            })
            .join('');
          return (
            `<tr data-r="${rowIdx}" tabindex="0" class="${ok ? 'rowok' : ''}">` +
            `<td>${inRow.join('</td><td>')}</td>` +
            hidCells +
            `<td>${outVal.toFixed(2)}</td>` +
            `<td>${pred}</td>` +
            `<td>${target}</td>` +
            `<td class="${ok ? 'ok' : 'bad'}">${ok ? '✓' : '✗'}</td>` +
            `</tr>`
          );
        })
        .join('');
    }

    const accEl = document.getElementById('acc');
    if (accEl) {
      accEl.textContent = `accuracy ${currentEval.rowsCorrect}/${currentEval.totalRows}`;
    }

    plotView?.recompute(currentEval);
    showActiveRow();
    renderScore();
  }

  async function abandonIfRunning(): Promise<void> {
    const st = activeState();
    if (st.phase !== 'running') {
      return;
    }
    const hadServerRun = currentUser !== null && st.runId !== null;
    st.params = zeroWeights(activeLevel());
    st.phase = 'ready';
    st.runId = null;
    st.expiresAtMs = null;
    st.final = null;
    if (hadServerRun) {
      try {
        await api.abandonRun();
      } catch {
        // best-effort cleanup when switching levels.
      }
    }
  }

  async function switchLevel(nextIdx: number): Promise<void> {
    if (nextIdx < 0 || nextIdx >= allLevels.length) {
      return;
    }
    if (nextIdx !== currentIdx) {
      await abandonIfRunning();
      currentIdx = nextIdx;
    }
    closeList();
    renderPuzzle();
  }

  async function handleStart(): Promise<void> {
    const lvl = activeLevel();
    const st = activeState();
    if (st.phase !== 'ready') {
      return;
    }
    const startBtn = getEl<HTMLButtonElement>('start');
    startBtn.disabled = true;

    try {
      if (currentUser) {
        const resp = await api.startRun(lvl.id);
        st.runId = resp.run_id;
        st.expiresAtMs = Date.parse(resp.expires_at);
      } else {
        st.runId = null;
        st.expiresAtMs = Date.now() + lvl.timeLimit * 1000;
      }
      st.phase = 'running';
      st.final = null;
      renderScore();
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.detail
          : 'Could not start run. Is the server running?';
      const statusEl = getEl<HTMLElement>('status');
      statusEl.dataset.msg = msg;
      statusEl.textContent = msg;
    } finally {
      startBtn.disabled = false;
    }
  }

  async function handleSubmit(timeout: boolean): Promise<void> {
    const lvl = activeLevel();
    const st = activeState();
    if (st.phase !== 'running' || submitting) {
      return;
    }
    if (!currentUser) {
      const left = timeout ? 0 : secondsRemaining(lvl, st);
      const ev = evaluate(lvl, st.params.weights, st.params.biases, left);
      st.final = {
        score: ev.score,
        rowsCorrect: ev.rowsCorrect,
        totalRows: ev.totalRows,
        worstMarginUnits: ev.worstMarginUnits,
        marginBonus: ev.marginBonus,
        secondsLeft: left,
        saved: false,
        timeout,
        myRank: null,
        splashLabel: null,
        errorMsg: null,
      };
      st.phase = 'done';
      if (ev.isSolved) {
        solvedIds.add(lvl.id);
        renderLevelLists();
      }
      renderScore();
      return;
    }

    if (!st.runId) {
      return;
    }
    submitting = true;
    renderScore();

    try {
      const res: SubmitRunResponse = await api.submitRun(
        st.runId,
        st.params.weights,
        st.params.biases,
      );
      const splashLabel = pickSplashLabel(
        res.score,
        res.prev_best_score,
        res.my_rank,
        res.prev_rank,
      );
      st.final = {
        score: res.score,
        rowsCorrect: res.rows_correct,
        totalRows: res.total_rows,
        worstMarginUnits: res.worst_margin_units,
        marginBonus: res.margin_bonus,
        secondsLeft: res.seconds_left,
        saved: true,
        timeout,
        myRank: res.my_rank,
        splashLabel,
        errorMsg: null,
      };
      st.runId = null;
      st.phase = 'done';
      const prevBest = bestScores.get(lvl.id);
      if (prevBest === undefined || res.score > prevBest) {
        bestScores.set(lvl.id, res.score);
      }
      if (res.rows_correct === res.total_rows) {
        solvedIds.add(lvl.id);
        renderLevelLists();
      }
      if (splashLabel !== null) {
        launchConfetti(document.getElementById('submit'));
      }
    } catch (err) {
      const detail =
        err instanceof ApiError ? err.detail : 'Submission failed.';
      const ev = evaluate(lvl, st.params.weights, st.params.biases, 0);
      st.final = {
        score: ev.score,
        rowsCorrect: ev.rowsCorrect,
        totalRows: ev.totalRows,
        worstMarginUnits: ev.worstMarginUnits,
        marginBonus: ev.marginBonus,
        secondsLeft: 0,
        saved: false,
        timeout,
        myRank: null,
        splashLabel: null,
        errorMsg: detail,
      };
      st.runId = null;
      st.phase = 'done';
    } finally {
      submitting = false;
      renderScore();
    }
  }

  function handleRetry(): void {
    const lvl = activeLevel();
    const st = activeState();
    st.params = zeroWeights(lvl);
    st.phase = 'ready';
    st.runId = null;
    st.expiresAtMs = null;
    st.final = null;
    renderPuzzle();
  }

  function handleResetWeights(): void {
    const lvl = activeLevel();
    const st = activeState();
    if (st.phase !== 'running') {
      return;
    }
    const btn = getEl<HTMLButtonElement>('reset');
    if (!btn.classList.contains('armed')) {
      btn.classList.add('armed');
      btn.textContent = 'Confirm reset';
      if (resetTimer !== null) {
        window.clearTimeout(resetTimer);
      }
      resetTimer = window.setTimeout(() => {
        const currentBtn = document.getElementById('reset');
        if (currentBtn) {
          currentBtn.classList.remove('armed');
          currentBtn.textContent = 'Reset';
        }
      }, 3000);
      return;
    }
    if (resetTimer !== null) {
      window.clearTimeout(resetTimer);
      resetTimer = null;
    }
    const fresh = zeroWeights(lvl);
    Object.assign(st.params.weights, fresh.weights);
    Object.assign(st.params.biases, fresh.biases);
    btn.classList.remove('armed');
    btn.textContent = 'Reset';
    updatePuzzle();
  }

  function renderPuzzle(): void {
    plotView?.destroy();
    plotView = null;
    netView = null;

    const lvl = activeLevel();
    const st = activeState();
    const targetHash = `#${encodeURIComponent(lvl.id)}`;
    if (window.location.hash !== targetHash) {
      window.history.replaceState(null, '', targetHash);
    }
    levelsBtn.textContent = `LEVEL ${currentIdx + 1}/${allLevels.length}`;
    prevBtn.disabled = currentIdx === 0;
    nextBtn.disabled = currentIdx === allLevels.length - 1;
    renderLevelLists();
    showOnly('puzzle');

    const hiddenNames = lvl.hasHidden ? (lvl.names[1] ?? []) : [];
    const inHead = (lvl.names[0] ?? [])
      .map((name) => `<th>${escHtml(name)}</th>`)
      .join('');
    const hidHead = hiddenNames
      .map((h) => `<th>${escHtml(h)}<br><span class="z">z → ReLU</span></th>`)
      .join('');
    const zHelp =
      hiddenNames.length > 0
        ? '<p class="help">z is a neuron\'s sum before ReLU: ReLU turns any negative z into 0.</p>'
        : '';

    puzzleEl.className = 'puzzle live';
    puzzleEl.innerHTML =
      `<div class="head">` +
      `<div class="info"><span class="cat">${escHtml(lvl.category)}</span>` +
      `<h2>Level ${currentIdx + 1}: ${escHtml(lvl.name)}</h2>` +
      `<p>${escHtml(lvl.description)} The network predicts 1 when its output is above 0.</p></div>` +
      `<div class="tcell"><div class="timer" id="timer" role="timer" aria-label="Time left"></div>` +
      `<button class="startbtn" id="start" type="button">Start</button></div>` +
      `<div class="helpwrap"><button class="qbtn" id="qbtn" type="button" aria-label="How to play" aria-expanded="false">?</button>` +
      `<div class="pop" id="pop" role="tooltip">` +
      `<p class="help">Press Start to reveal the network and start the clock.</p>` +
      `<p class="help">Drag a line or a node up or down to change its value, like a knob. Values snap to 0.05 and stay between −1 and 1. Tab to a line and use the arrow keys to nudge it.</p>` +
      `<p class="help">Hover a row to see that input flow through the network; click a row to pin it. The italic number near each line's end is what it carries: weight × incoming value.</p>` +
      zHelp +
      `<p class="help">Score = rows correct × 1000 + margin bonus + seconds left. With every row right, the margin bonus (up to 250 per row) rewards outputs that clear 0 by more. Time only breaks ties after that.</p>` +
      `<p class="help">New to neural networks? Open HELP in the top bar for a walkthrough.</p>` +
      `</div></div></div>` +
      `<div class="netwrap"><svg class="net" id="net" role="group" aria-label="Network"></svg></div>` +
      `<div class="side">` +
      `<div class="ttwrap"><table class="${hiddenNames.length >= 3 ? 'wide' : ''}">` +
      `<thead><tr>${inHead}${hidHead}<th>out</th><th>pred</th><th>want</th><th></th></tr></thead>` +
      `<tbody class="ttbody" id="tt"></tbody></table></div>` +
      `<div class="lower">` +
      `<figure class="plotwrap">` +
      `<div class="plothead"><span class="plotttl">Decision boundary</span>` +
      `<span class="helpwrap"><button class="qbtn small" id="pqbtn" type="button" aria-label="How to read the decision boundary" aria-expanded="false">?</button>` +
      `<span class="pop" id="ppop" role="tooltip"><span class="help">${escHtml(
        plotCaption(lvl.layers[0] ?? 1),
      )}</span></span></span></div>` +
      `<canvas id="plot" class="plotcanvas" role="img" aria-label="Decision boundary plot"></canvas>` +
      `<div class="cbar" id="cbar"><span id="cblo"></span><span class="cbgrad"></span><span id="cbhi"></span></div>` +
      `</figure>` +
      `<div class="scorebox">` +
      `<div class="acc" id="acc"></div>` +
      `<div class="scoreline"><span class="slabel">score</span><span class="scorewrap"><span class="score" id="score"></span><span class="splash" id="splash" role="status" hidden>Solved!</span></span></div>` +
      `<div class="breakdown" id="breakdown"></div>` +
      `<div class="breakdown" id="marginline"></div>` +
      `<div class="btnrow"><button class="submit" id="submit" type="button">Submit</button>` +
      `<button class="submit" id="nextlvl" type="button" hidden>Next →</button>` +
      `<button class="resetbtn" id="reset" type="button">Reset</button></div>` +
      `<div class="status" id="status" aria-live="polite"></div>` +
      `</div></div></div>`;

    getEl<HTMLButtonElement>('start').addEventListener('click', () => {
      void handleStart();
    });
    getEl<HTMLButtonElement>('reset').addEventListener(
      'click',
      handleResetWeights,
    );
    getEl<HTMLButtonElement>('submit').addEventListener('click', () => {
      if (activeState().phase === 'done') {
        handleRetry();
      } else {
        void handleSubmit(false);
      }
    });
    getEl<HTMLButtonElement>('nextlvl').addEventListener('click', () => {
      void switchLevel(currentIdx + 1);
    });
    getEl<HTMLButtonElement>('qbtn').addEventListener('click', () => {
      const open = getEl('pop').classList.toggle('open');
      getEl('qbtn').setAttribute('aria-expanded', String(open));
    });
    getEl<HTMLButtonElement>('pqbtn').addEventListener('click', () => {
      const open = getEl('ppop').classList.toggle('open');
      getEl('pqbtn').setAttribute('aria-expanded', String(open));
    });

    const ttEl = getEl<HTMLElement>('tt');
    ttEl.addEventListener('mouseover', (ev) => {
      const tr = (ev.target as Element).closest<HTMLElement>('tr');
      if (tr && tr.dataset.r !== undefined) {
        activeRow = Number(tr.dataset.r);
        showActiveRow();
      }
    });
    ttEl.addEventListener('mouseleave', () => {
      activeRow = pinnedRow;
      showActiveRow();
    });
    ttEl.addEventListener('focusin', (ev) => {
      const tr = (ev.target as Element).closest<HTMLElement>('tr');
      if (tr && tr.dataset.r !== undefined) {
        activeRow = Number(tr.dataset.r);
        showActiveRow();
      }
    });
    ttEl.addEventListener('click', (ev) => {
      const tr = (ev.target as Element).closest<HTMLElement>('tr');
      if (!tr || tr.dataset.r === undefined) {
        return;
      }
      const r = Number(tr.dataset.r);
      pinnedRow = pinnedRow === r ? null : r;
      activeRow = pinnedRow;
      showActiveRow();
    });

    activeRow = null;
    pinnedRow = null;

    const svgEl = document.getElementById('net') as SVGSVGElement | null;
    if (svgEl) {
      netView = mountNetwork(
        svgEl,
        lvl,
        st.params,
        () => activeState().phase === 'running',
        updatePuzzle,
      );
    }

    const canvasEl = document.getElementById(
      'plot',
    ) as HTMLCanvasElement | null;
    if (canvasEl) {
      plotView = mountPlot(
        canvasEl,
        document.getElementById('cbar'),
        document.getElementById('cblo'),
        document.getElementById('cbhi'),
        lvl,
        st.params,
        (row) => {
          activeRow = row !== null ? row : pinnedRow;
          showActiveRow();
        },
        (row) => {
          pinnedRow = pinnedRow === row ? null : row;
          activeRow = pinnedRow;
          showActiveRow();
        },
      );
    }

    updatePuzzle();
  }

  // top-bar navigation and panel toggles.
  prevBtn.addEventListener('click', () => {
    void switchLevel(currentIdx - 1);
  });
  nextBtn.addEventListener('click', () => {
    void switchLevel(currentIdx + 1);
  });
  levelsBtn.addEventListener('click', () => {
    if (!homePanel.hidden) {
      return;
    }
    const open = listEl.hidden;
    if (open) {
      renderLevelLists();
    }
    listEl.hidden = !open;
    levelsBtn.setAttribute('aria-expanded', String(open));
  });
  listEl.addEventListener('click', (ev) => {
    const btn = (ev.target as Element).closest<HTMLButtonElement>('button');
    if (btn && btn.dataset.k !== undefined) {
      void switchLevel(Number(btn.dataset.k));
    }
  });
  homeGridEl.addEventListener('click', (ev) => {
    const btn = (ev.target as Element).closest<HTMLButtonElement>('button');
    if (btn && btn.dataset.k !== undefined) {
      void switchLevel(Number(btn.dataset.k));
    }
  });
  getEl('home').addEventListener('click', () => {
    renderLevelLists();
    showOnly('home');
  });
  getEl('helpbtn').addEventListener('click', () => {
    if (helpPanel.hidden) {
      showOnly('help');
    } else {
      showOnly('puzzle');
    }
  });
  getEl('helpback').addEventListener('click', () => showOnly('puzzle'));
  getEl('board').addEventListener('click', () => {
    if (boardPanel.hidden) {
      showOnly('board');
      void leaderboard.open(currentIdx);
    } else {
      showOnly('puzzle');
    }
  });
  getEl('boardback').addEventListener('click', () => showOnly('puzzle'));

  function closeHelpPopovers(): void {
    const pop = document.getElementById('pop');
    const qbtn = document.getElementById('qbtn');
    if (pop?.classList.contains('open')) {
      pop.classList.remove('open');
      qbtn?.setAttribute('aria-expanded', 'false');
    }
    const ppop = document.getElementById('ppop');
    const pqbtn = document.getElementById('pqbtn');
    if (ppop?.classList.contains('open')) {
      ppop.classList.remove('open');
      pqbtn?.setAttribute('aria-expanded', 'false');
    }
  }

  // auth controls, click-outside popover dismissal, and Escape shortcuts.
  document.addEventListener('click', (ev) => {
    const target = ev.target as Element;
    if (target.closest('[data-signin]')) {
      redirectToGitHubLogin();
      return;
    }
    if (!target.closest('.accountwrap')) {
      closeAccountMenu();
    }
    if (!target.closest('#list') && !target.closest('#levels')) {
      closeList();
    }
    if (!target.closest('.helpwrap')) {
      closeHelpPopovers();
    }
  });

  document.addEventListener('keydown', (ev) => {
    if (ev.key !== 'Escape') {
      return;
    }
    const hadOverlay =
      !accountMenu.hidden ||
      !listEl.hidden ||
      Boolean(document.querySelector('.pop.open'));
    closeAccountMenu();
    closeList();
    closeHelpPopovers();
    if (!hadOverlay && puzzleEl.hidden) {
      showOnly('puzzle');
    }
  });

  window.addEventListener('hashchange', () => {
    const slug = decodeURIComponent(window.location.hash.slice(1));
    const nextIdx = allLevels.findIndex((lvl) => lvl.id === slug);
    if (nextIdx >= 0 && nextIdx !== currentIdx) {
      void switchLevel(nextIdx);
    }
  });

  window.addEventListener('beforeunload', (ev) => {
    if (currentUser !== null && activeState().phase === 'running') {
      ev.preventDefault();
    }
  });

  userBtn.addEventListener('click', () => {
    if (!currentUser) {
      redirectToGitHubLogin();
      return;
    }
    const open = accountMenu.hidden;
    accountMenu.hidden = !open;
    userBtn.setAttribute('aria-expanded', String(open));
  });

  logoutBtn.addEventListener('click', () => {
    void api.logout().then(() => {
      currentUser = null;
      solvedIds.clear();
      bestScores.clear();
      renderAccount();
      renderLevelLists();
      renderScore();
      if (!boardPanel.hidden) {
        void leaderboard.refresh();
      }
    });
  });

  deleteAccountBtn.addEventListener('click', () => {
    if (!deleteAccountBtn.classList.contains('armed')) {
      deleteAccountBtn.classList.add('armed');
      deleteAccountBtn.textContent = 'Confirm delete account';
      if (deleteTimer !== null) {
        window.clearTimeout(deleteTimer);
      }
      deleteTimer = window.setTimeout(() => {
        deleteAccountBtn.classList.remove('armed');
        deleteAccountBtn.textContent = 'Delete account';
      }, 4000);
      return;
    }
    if (deleteTimer !== null) {
      window.clearTimeout(deleteTimer);
      deleteTimer = null;
    }
    void api.deleteAccount().then(() => {
      currentUser = null;
      solvedIds.clear();
      bestScores.clear();
      closeAccountMenu();
      renderAccount();
      renderLevelLists();
      renderScore();
      if (!boardPanel.hidden) {
        void leaderboard.refresh();
      }
    });
  });

  // dark mode toggle persisted in localStorage.
  function isDark(): boolean {
    const theme = document.documentElement.dataset.theme;
    return theme
      ? theme === 'dark'
      : matchMedia('(prefers-color-scheme: dark)').matches;
  }

  try {
    const savedTheme = localStorage.getItem('theme');
    if (savedTheme === 'light' || savedTheme === 'dark') {
      document.documentElement.dataset.theme = savedTheme;
    }
  } catch {
    // ignore storage errors in restricted browser contexts.
  }

  getEl('theme').addEventListener('click', () => {
    const next = isDark() ? 'light' : 'dark';
    document.documentElement.dataset.theme = next;
    try {
      localStorage.setItem('theme', next);
    } catch {
      // ignore storage errors.
    }
    if (currentEval) {
      plotView?.draw(activeRow, currentEval);
    }
  });

  matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => {
    if (currentEval) {
      plotView?.draw(activeRow, currentEval);
    }
  });

  // 250ms timer tick for smooth countdown and auto-submit at 0:00.
  window.setInterval(() => {
    const lvl = activeLevel();
    const st = activeState();
    if (st.phase === 'running' && secondsRemaining(lvl, st) === 0) {
      void handleSubmit(true);
    } else if (st.phase === 'running') {
      renderScore();
    }
  }, 250);

  renderAccount();
  renderPuzzle();
  if (!hasDirectTarget) {
    showOnly('home');
    window.history.replaceState(null, '', window.location.pathname);
  }

  // resolve initial GitHub session from /api/me.
  void api
    .getMe()
    .then((user) => {
      currentUser = user;
      solvedIds.clear();
      bestScores.clear();
      if (user) {
        for (const id of user.solved_level_ids) {
          solvedIds.add(id);
        }
        for (const [id, score] of Object.entries(user.best_scores)) {
          bestScores.set(id, score);
        }
      }
      renderAccount();
      renderLevelLists();
      renderScore();
    })
    .catch(() => {
      // keep guest mode if backend is unreachable during standalone UI preview.
    });
}

bootstrap();

if (__DEMO_BUILD__) {
  void import('./ui/demo')
    .then((demo) => demo.mountDemoPanel())
    .catch(() => {
      // demo panel is optional; ignore load failures.
    });
}
