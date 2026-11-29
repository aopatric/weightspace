import { describe, expect, it } from 'vitest';

import rawVectors from '../../shared/engine-test-vectors.json';
import {
  computeMarginBonus,
  EngineValidationError,
  evaluate,
} from '../src/engine';
import {
  getLevel,
  LevelValidationError,
  loadLevels,
  zeroWeights,
} from '../src/levels';

interface EngineTestVector {
  name: string;
  level_id: string;
  w: Record<string, number>;
  b: Record<string, number>;
  seconds_left: number;
  expected: {
    rows_correct: number;
    total_rows: number;
    predictions: number[];
    outputs_units: number[];
    hidden_z_units: number[][] | null;
    hidden_a_units: number[][] | null;
    worst_margin_units: number;
    margin_bonus: number;
    score: number;
  };
}

// json import infers a per-element union of literal shapes; narrow via unknown.
const vectors = rawVectors as unknown as EngineTestVector[];

describe('shared engine parity vectors', () => {
  it.each(vectors)('matches python vector: $name', (vec) => {
    const level = getLevel(vec.level_id);
    const result = evaluate(level, vec.w, vec.b, vec.seconds_left);

    expect(result.rowsCorrect).toBe(vec.expected.rows_correct);
    expect(result.totalRows).toBe(vec.expected.total_rows);
    expect(result.predictions).toEqual(vec.expected.predictions);
    expect(result.outputsUnits).toEqual(vec.expected.outputs_units);
    expect(result.hiddenZUnits).toEqual(vec.expected.hidden_z_units);
    expect(result.hiddenAUnits).toEqual(vec.expected.hidden_a_units);
    expect(result.worstMarginUnits).toBe(vec.expected.worst_margin_units);
    expect(result.marginBonus).toBe(vec.expected.margin_bonus);
    expect(result.score).toBe(vec.expected.score);
    expect(result.isSolved).toBe(
      vec.expected.rows_correct === vec.expected.total_rows,
    );
  });
});

describe('levels loader and zero-weights baseline', () => {
  it('loads all 43 levels with expected category counts', () => {
    const allLevels = loadLevels();
    expect(allLevels).toHaveLength(43);

    const firstSteps = allLevels.filter((l) => l.category === 'First Steps');
    const hiddenWorld = allLevels.filter(
      (l) => l.category === 'A Hidden World',
    );
    expect(firstSteps).toHaveLength(25);
    expect(hiddenWorld).toHaveLength(18);
  });

  it('evaluates zero weights cleanly on every level', () => {
    for (const level of loadLevels()) {
      const { weights, biases } = zeroWeights(level);
      const res = evaluate(level, weights, biases, 0);
      expect(res.totalRows).toBe(level.targets.length);
      expect(res.marginBonus).toBe(0);
    }
  });

  it('throws LevelValidationError for unknown level ids', () => {
    expect(() => getLevel('does-not-exist')).toThrow(LevelValidationError);
  });
});

describe('computeMarginBonus', () => {
  it('uses exact half-up rounding and caps at bestMarginUnits', () => {
    expect(computeMarginBonus(0, 10, 4)).toBe(0);
    expect(computeMarginBonus(-5, 10, 4)).toBe(0);
    expect(computeMarginBonus(10, null, 4)).toBe(0);
    expect(computeMarginBonus(10, 10, 4)).toBe(1000);
    expect(computeMarginBonus(15, 10, 4)).toBe(1000);
    // 250 * 2 * (1 / 4) = 125.0 exact
    expect(computeMarginBonus(1, 4, 2)).toBe(125);
    // 250 * 1 * (1 / 200) = 1.25 -> 1; 250 * 1 * (3 / 200) = 3.75 -> 4
    expect(computeMarginBonus(1, 200, 1)).toBe(1);
    expect(computeMarginBonus(3, 200, 1)).toBe(4);
    // exact .5 tie: 250 * 1 * (1 / 500) = 0.5 -> rounds half-up to 1
    expect(computeMarginBonus(1, 500, 1)).toBe(1);
  });
});

describe('engine validation', () => {
  it('rejects out-of-range weights, floats, bad keys, and bad timing', () => {
    const notLevel = getLevel('not');

    expect(() => evaluate(notLevel, { 'x1-y': 21 }, { y: 0 }, 0)).toThrow(
      EngineValidationError,
    );
    expect(() => evaluate(notLevel, { 'x1-y': -21 }, { y: 0 }, 0)).toThrow(
      EngineValidationError,
    );
    expect(() => evaluate(notLevel, { 'x1-y': 1.5 }, { y: 0 }, 0)).toThrow(
      EngineValidationError,
    );
    expect(() => evaluate(notLevel, {}, { y: 0 }, 0)).toThrow(
      EngineValidationError,
    );
    expect(() =>
      evaluate(notLevel, { 'x1-y': 0, extra: 0 }, { y: 0 }, 0),
    ).toThrow(EngineValidationError);
    expect(() => evaluate(notLevel, { 'x1-y': 0 }, { y: 25 }, 0)).toThrow(
      EngineValidationError,
    );
    expect(() => evaluate(notLevel, { 'x1-y': 0 }, { y: 0 }, -1)).toThrow(
      EngineValidationError,
    );
    expect(() =>
      evaluate(notLevel, { 'x1-y': 0 }, { y: 0 }, notLevel.timeLimit + 1),
    ).toThrow(EngineValidationError);
    expect(() => evaluate(notLevel, { 'x1-y': 0 }, { y: 0 }, 1.5)).toThrow(
      EngineValidationError,
    );
  });

  it('rejects unsupported level types', () => {
    const badLevel = { ...getLevel('not'), type: 'cnn' };
    expect(() => evaluate(badLevel, { 'x1-y': 0 }, { y: 0 }, 0)).toThrow(
      EngineValidationError,
    );
  });
});
