import { describe, expect, it } from 'vitest';

import { pickSplashLabel } from '../src/ui/format';

describe('pickSplashLabel', () => {
  it('follows Rank #1 -> Top 10 -> Top 50 -> Top 100 -> High score! priority', () => {
    // first run on a level enters the matching bracket directly.
    expect(pickSplashLabel(2500, null, 1, null)).toBe('Rank #1!');
    expect(pickSplashLabel(2500, null, 7, null)).toBe('Top 10!');
    expect(pickSplashLabel(2500, null, 42, null)).toBe('Top 50!');
    expect(pickSplashLabel(2500, null, 99, null)).toBe('Top 100!');
    expect(pickSplashLabel(2500, null, 150, null)).toBe('High score!');

    // moving up into a higher bracket shows the new bracket.
    expect(pickSplashLabel(2600, 2500, 1, 5)).toBe('Rank #1!');
    expect(pickSplashLabel(2600, 2500, 8, 25)).toBe('Top 10!');
    expect(pickSplashLabel(2600, 2500, 40, 80)).toBe('Top 50!');
    expect(pickSplashLabel(2600, 2500, 90, 140)).toBe('Top 100!');

    // beating your personal best within the same bracket shows High score!
    expect(pickSplashLabel(2600, 2500, 1, 1)).toBe('High score!');
    expect(pickSplashLabel(2600, 2500, 4, 9)).toBe('High score!');
    expect(pickSplashLabel(2600, 2500, 20, 45)).toBe('High score!');
    expect(pickSplashLabel(2600, 2500, 60, 95)).toBe('High score!');
    expect(pickSplashLabel(2600, 2500, 120, 150)).toBe('High score!');

    // tying or scoring lower than your previous best shows no splash.
    expect(pickSplashLabel(2500, 2500, 1, 1)).toBeNull();
    expect(pickSplashLabel(2400, 2500, 1, 1)).toBeNull();
  });
});
