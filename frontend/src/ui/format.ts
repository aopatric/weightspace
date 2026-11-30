/**
 * shared formatting and escaping helpers for weightspace UI modules.
 */

import { UNIT_SINGLE_LAYER } from '../levels';

/** converts an integer weight or bias unit in [-20, 20] to its float value. */
export function unitToFloat(units: number): number {
  return units * UNIT_SINGLE_LAYER;
}

/** formats a signed decimal value with Unicode minus and 2 decimal places. */
export function fmtSigned(value: number): string {
  const sign = value < 0 ? '−' : value > 0 ? '+' : ' ';
  return `${sign}${Math.abs(value).toFixed(2)}`;
}

/** formats remaining seconds as M:SS. */
export function fmtTimer(seconds: number): string {
  const clamped = Math.max(0, Math.floor(seconds));
  const mins = Math.floor(clamped / 60);
  const secs = clamped % 60;
  return `${mins}:${String(secs).padStart(2, '0')}`;
}

/** formats an ISO timestamp string into local YYYY-MM-DD HH:MM. */
export function fmtTimestamp(iso: string): string {
  const date = new Date(iso);
  const pad = (n: number): string => String(n).padStart(2, '0');
  return (
    `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ` +
    `${pad(date.getHours())}:${pad(date.getMinutes())}`
  );
}

/** escapes HTML special characters for safe interpolation. */
export function escHtml(value: string): string {
  return value.replace(/[&<>"']/g, (ch) => {
    switch (ch) {
      case '&':
        return '&amp;';
      case '<':
        return '&lt;';
      case '>':
        return '&gt;';
      case '"':
        return '&quot;';
      default:
        return '&#39;';
    }
  });
}

function rankBracket(rank: number | null): number | null {
  if (rank === null || rank < 1) {
    return null;
  }
  if (rank === 1) {
    return 1;
  }
  if (rank <= 10) {
    return 10;
  }
  if (rank <= 50) {
    return 50;
  }
  if (rank <= 100) {
    return 100;
  }
  return null;
}

/**
 * chooses the celebration splash label for a submitted ranked run.
 *
 * priority: Rank #1! -> Top 10! -> Top 50! -> Top 100! -> High score!
 * entering a higher rank bracket shows that bracket; beating your personal
 * best without moving up a bracket shows "High score!". returns null if the
 * run did not beat prevBestScore.
 */
export function pickSplashLabel(
  score: number,
  prevBestScore: number | null,
  newRank: number | null,
  prevRank: number | null,
): string | null {
  const isNewBest = prevBestScore === null || score > prevBestScore;
  if (!isNewBest) {
    return null;
  }
  const newBracket = rankBracket(newRank);
  const oldBracket = rankBracket(prevRank);
  if (newBracket !== null && (oldBracket === null || newBracket < oldBracket)) {
    return newBracket === 1 ? 'Rank #1!' : `Top ${newBracket}!`;
  }
  return 'High score!';
}
