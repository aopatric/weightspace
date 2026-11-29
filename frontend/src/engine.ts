/**
 * exact integer forward pass, margin, and scoring mirror of backend/engine.py.
 *
 * all weights and biases are integers in [-20, 20] where 1 unit = 0.05.
 * integer arithmetic guarantees bit-for-bit parity with the python server.
 */

import type { Level } from './levels';

export const MIN_WEIGHT_UNIT = -20;
export const MAX_WEIGHT_UNIT = 20;
export const BIAS_SCALE_HIDDEN = 20;
export const POINTS_PER_CORRECT_ROW = 1000;
export const MAX_BONUS_PER_ROW = 250;
export const TIME_WEIGHT = 1;

/** error raised when submitted weights, biases, or timing values are invalid. */
export class EngineValidationError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'EngineValidationError';
  }
}

/** complete evaluation breakdown for a single network state. */
export interface EvalResult {
  readonly rowsCorrect: number;
  readonly totalRows: number;
  readonly predictions: readonly number[];
  readonly outputsUnits: readonly number[];
  readonly hiddenZUnits: readonly (readonly number[])[] | null;
  readonly hiddenAUnits: readonly (readonly number[])[] | null;
  readonly worstMarginUnits: number;
  readonly marginBonus: number;
  readonly secondsLeft: number;
  readonly score: number;
  readonly isSolved: boolean;
}

function requireIntInRange(
  value: unknown,
  label: string,
  minValue: number,
  maxValue: number,
): number {
  if (typeof value !== 'number' || !Number.isInteger(value)) {
    throw new EngineValidationError(
      `${label} must be an integer, got ${String(value)}.`,
    );
  }
  if (value < minValue || value > maxValue) {
    throw new EngineValidationError(
      `${label} must be in [${minValue}, ${maxValue}], got ${value}.`,
    );
  }
  return value;
}

function validateExactKeys(
  record: Readonly<Record<string, number>>,
  expected: readonly string[],
  kind: string,
): void {
  const expectedSet = new Set(expected);
  const actualKeys = Object.keys(record);
  const actualSet = new Set(actualKeys);

  const missing = expected.filter((k) => !actualSet.has(k)).sort();
  const extra = actualKeys.filter((k) => !expectedSet.has(k)).sort();
  if (missing.length > 0 || extra.length > 0) {
    const parts: string[] = [];
    if (missing.length > 0) {
      parts.push(`missing [${missing.join(', ')}]`);
    }
    if (extra.length > 0) {
      parts.push(`unexpected [${extra.join(', ')}]`);
    }
    throw new EngineValidationError(
      `Invalid ${kind} keys: ${parts.join(', ')}.`,
    );
  }
}

/**
 * computes the integer margin bonus using exact integer half-up rounding.
 *
 * @param worstMarginUnits minimum signed margin across all truth-table rows.
 * @param bestMarginUnits proven optimal margin in output units, or null.
 * @param numRows total number of rows in the level's truth table.
 * @returns integer margin bonus points awarded.
 */
export function computeMarginBonus(
  worstMarginUnits: number,
  bestMarginUnits: number | null,
  numRows: number,
): number {
  if (bestMarginUnits === null || worstMarginUnits <= 0) {
    return 0;
  }
  const effective = Math.min(worstMarginUnits, bestMarginUnits);
  const numerator =
    2 * MAX_BONUS_PER_ROW * numRows * effective + bestMarginUnits;
  return Math.floor(numerator / (2 * bestMarginUnits));
}

function evalSingleLayer(
  level: Level,
  weights: Readonly<Record<string, number>>,
  biases: Readonly<Record<string, number>>,
): {
  outputsUnits: number[];
  hiddenZUnits: null;
  hiddenAUnits: null;
} {
  const inputNames = level.names[0] ?? [];
  const outName = level.names[1]?.[0] ?? 'y';
  const outBias = requireIntInRange(
    biases[outName],
    `bias '${outName}'`,
    MIN_WEIGHT_UNIT,
    MAX_WEIGHT_UNIT,
  );
  const wVec = inputNames.map((src) => {
    const key = `${src}-${outName}`;
    return requireIntInRange(
      weights[key],
      `weight '${key}'`,
      MIN_WEIGHT_UNIT,
      MAX_WEIGHT_UNIT,
    );
  });

  const outputsUnits = level.inputs.map((row) => {
    let total = outBias;
    for (let i = 0; i < row.length; i += 1) {
      total += (row[i] ?? 0) * (wVec[i] ?? 0);
    }
    return total;
  });

  return { outputsUnits, hiddenZUnits: null, hiddenAUnits: null };
}

function evalHiddenLayer(
  level: Level,
  weights: Readonly<Record<string, number>>,
  biases: Readonly<Record<string, number>>,
): {
  outputsUnits: number[];
  hiddenZUnits: number[][];
  hiddenAUnits: number[][];
} {
  const inputNames = level.names[0] ?? [];
  const hiddenNames = level.names[1] ?? [];
  const outName = level.names[2]?.[0] ?? 'y';

  const w1 = hiddenNames.map((hName) =>
    inputNames.map((src) => {
      const key = `${src}-${hName}`;
      return requireIntInRange(
        weights[key],
        `weight '${key}'`,
        MIN_WEIGHT_UNIT,
        MAX_WEIGHT_UNIT,
      );
    }),
  );
  const b1 = hiddenNames.map((hName) =>
    requireIntInRange(
      biases[hName],
      `bias '${hName}'`,
      MIN_WEIGHT_UNIT,
      MAX_WEIGHT_UNIT,
    ),
  );
  const w2 = hiddenNames.map((hName) => {
    const key = `${hName}-${outName}`;
    return requireIntInRange(
      weights[key],
      `weight '${key}'`,
      MIN_WEIGHT_UNIT,
      MAX_WEIGHT_UNIT,
    );
  });
  const b2 = requireIntInRange(
    biases[outName],
    `bias '${outName}'`,
    MIN_WEIGHT_UNIT,
    MAX_WEIGHT_UNIT,
  );

  const hiddenZUnits: number[][] = [];
  const hiddenAUnits: number[][] = [];
  const outputsUnits: number[] = [];

  for (const row of level.inputs) {
    const zRow: number[] = [];
    const aRow: number[] = [];
    let outVal = BIAS_SCALE_HIDDEN * b2;

    for (let hIdx = 0; hIdx < hiddenNames.length; hIdx += 1) {
      let z = b1[hIdx] ?? 0;
      const hWeights = w1[hIdx] ?? [];
      for (let i = 0; i < row.length; i += 1) {
        z += (row[i] ?? 0) * (hWeights[i] ?? 0);
      }
      const a = z > 0 ? z : 0;
      zRow.push(z);
      aRow.push(a);
      outVal += a * (w2[hIdx] ?? 0);
    }

    hiddenZUnits.push(zRow);
    hiddenAUnits.push(aRow);
    outputsUnits.push(outVal);
  }

  return { outputsUnits, hiddenZUnits, hiddenAUnits };
}

/**
 * evaluates weights and biases on a level using exact integer arithmetic.
 *
 * @param level puzzle level specification.
 * @param weights integer weight map keyed as "<src>-<dst>" in [-20, 20].
 * @param biases integer bias map keyed by node name in [-20, 20].
 * @param secondsLeft integer remaining seconds in [0, level.timeLimit].
 * @returns EvalResult matching backend/src/weightspace/engine.py.
 */
export function evaluate(
  level: Level,
  weights: Readonly<Record<string, number>>,
  biases: Readonly<Record<string, number>>,
  secondsLeft = 0,
): EvalResult {
  if (level.type !== 'mlp') {
    throw new EngineValidationError(`Unsupported level type: ${level.type}.`);
  }
  const validSeconds = requireIntInRange(
    secondsLeft,
    'seconds_left',
    0,
    level.timeLimit,
  );
  validateExactKeys(weights, level.weightKeys, 'weight');
  validateExactKeys(biases, level.biasKeys, 'bias');

  const forward = level.hasHidden
    ? evalHiddenLayer(level, weights, biases)
    : evalSingleLayer(level, weights, biases);

  const predictions: number[] = [];
  let rowsCorrect = 0;
  let worstMarginUnits = Number.POSITIVE_INFINITY;

  for (let i = 0; i < forward.outputsUnits.length; i += 1) {
    const out = forward.outputsUnits[i] ?? 0;
    const target = level.targets[i] ?? 0;
    const pred = out > 0 ? 1 : 0;
    predictions.push(pred);
    if (pred === target) {
      rowsCorrect += 1;
    }
    const margin = target === 1 ? out : out === 0 ? 0 : -out;
    if (margin < worstMarginUnits) {
      worstMarginUnits = margin;
    }
  }

  const totalRows = level.targets.length;
  const marginBonus = computeMarginBonus(
    worstMarginUnits,
    level.bestMarginUnits,
    totalRows,
  );
  const score =
    rowsCorrect * POINTS_PER_CORRECT_ROW +
    marginBonus +
    validSeconds * TIME_WEIGHT;

  return {
    rowsCorrect,
    totalRows,
    predictions,
    outputsUnits: forward.outputsUnits,
    hiddenZUnits: forward.hiddenZUnits,
    hiddenAUnits: forward.hiddenAUnits,
    worstMarginUnits,
    marginBonus,
    secondsLeft: validSeconds,
    score,
    isSolved: rowsCorrect === totalRows,
  };
}
