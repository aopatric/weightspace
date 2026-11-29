import rawLevels from '../../shared/levels.json';

export const UNIT_SINGLE_LAYER = 0.05;
export const UNIT_HIDDEN_LAYER = 0.0025;

/** raw JSON shape stored in shared/levels.json. */
interface RawLevel {
  id: string;
  type: string;
  category: string;
  name: string;
  description: string;
  layers: number[];
  names: string[][];
  rows: [number[], number][];
  time_limit: number;
  best_margin_units: number | null;
}

/** immutable specification of a single weightspace puzzle level. */
export interface Level {
  readonly id: string;
  readonly type: string;
  readonly category: string;
  readonly name: string;
  readonly description: string;
  readonly layers: readonly number[];
  readonly names: readonly (readonly string[])[];
  readonly inputs: readonly (readonly number[])[];
  readonly targets: readonly number[];
  readonly timeLimit: number;
  readonly bestMarginUnits: number | null;
  readonly weightKeys: readonly string[];
  readonly biasKeys: readonly string[];
  readonly hasHidden: boolean;
  readonly outputUnit: number;
}

/** error raised when a level definition fails structural validation. */
export class LevelValidationError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'LevelValidationError';
  }
}

function buildWeightKeys(names: readonly (readonly string[])[]): string[] {
  const keys: string[] = [];
  for (let layerIdx = 1; layerIdx < names.length; layerIdx += 1) {
    const prevLayer = names[layerIdx - 1];
    const currLayer = names[layerIdx];
    if (!prevLayer || !currLayer) {
      continue;
    }
    for (const targetNode of currLayer) {
      for (const sourceNode of prevLayer) {
        keys.push(`${sourceNode}-${targetNode}`);
      }
    }
  }
  return keys;
}

function buildBiasKeys(names: readonly (readonly string[])[]): string[] {
  const keys: string[] = [];
  for (let layerIdx = 1; layerIdx < names.length; layerIdx += 1) {
    const layer = names[layerIdx];
    if (layer) {
      keys.push(...layer);
    }
  }
  return keys;
}

function parseLevel(raw: RawLevel): Level {
  const inputs: number[][] = [];
  const targets: number[] = [];
  for (const [inputRow, target] of raw.rows) {
    inputs.push([...inputRow]);
    targets.push(target);
  }
  const hasHidden = raw.layers.length === 3;
  return {
    id: raw.id,
    type: raw.type,
    category: raw.category,
    name: raw.name,
    description: raw.description,
    layers: raw.layers,
    names: raw.names,
    inputs,
    targets,
    timeLimit: raw.time_limit,
    bestMarginUnits: raw.best_margin_units,
    weightKeys: buildWeightKeys(raw.names),
    biasKeys: buildBiasKeys(raw.names),
    hasHidden,
    outputUnit: hasHidden ? UNIT_HIDDEN_LAYER : UNIT_SINGLE_LAYER,
  };
}

let cachedLevels: readonly Level[] | null = null;
let cachedById: ReadonlyMap<string, Level> | null = null;

/**
 * loads and caches all static levels from shared/levels.json.
 *
 * @returns readonly array of parsed Level specifications.
 */
export function loadLevels(): readonly Level[] {
  if (cachedLevels === null) {
    const parsed = (rawLevels as RawLevel[]).map(parseLevel);
    const byId = new Map<string, Level>();
    for (const level of parsed) {
      if (byId.has(level.id)) {
        throw new LevelValidationError(`Duplicate level id: ${level.id}.`);
      }
      byId.set(level.id, level);
    }
    cachedLevels = parsed;
    cachedById = byId;
  }
  return cachedLevels;
}

/**
 * returns a single Level by slug id.
 *
 * @param levelId unique level slug identifier.
 * @returns matching Level specification.
 */
export function getLevel(levelId: string): Level {
  if (cachedById === null) {
    loadLevels();
  }
  const level = cachedById?.get(levelId);
  if (!level) {
    throw new LevelValidationError(`Unknown level id: ${levelId}.`);
  }
  return level;
}

/**
 * creates fresh all-zero weight and bias maps matching a level's topology.
 *
 * @param level puzzle level specification.
 * @returns zero-initialized weights and biases objects.
 */
export function zeroWeights(level: Level): {
  weights: Record<string, number>;
  biases: Record<string, number>;
} {
  const weights: Record<string, number> = {};
  for (const key of level.weightKeys) {
    weights[key] = 0;
  }
  const biases: Record<string, number> = {};
  for (const key of level.biasKeys) {
    biases[key] = 0;
  }
  return { weights, biases };
}
