/**
 * interactive SVG neural-network canvas with knob-style drag and hover tracing.
 */

import { MAX_WEIGHT_UNIT, MIN_WEIGHT_UNIT } from '../engine';
import type { EvalResult } from '../engine';
import type { Level } from '../levels';
import { UNIT_SINGLE_LAYER } from '../levels';
import { fmtSigned, unitToFloat } from './format';

const SVG_NS = 'http://www.w3.org/2000/svg';
const PX_PER_STEP = 6; // 120px per 1.00 = 6px per 0.05 unit

type Box = [number, number, number, number];

interface EdgeRef {
  vis: SVGPathElement;
  hl: SVGPathElement;
  hit: SVGPathElement;
  lbl: SVGTextElement;
  clbl: SVGTextElement;
  group: SVGGElement;
  from: string;
}

interface BiasNodeRef {
  bt: SVGTextElement;
  group: SVGGElement;
}

interface ValNodeRef {
  val: SVGTextElement;
  dead: SVGTextElement | null;
  group: SVGGElement;
  gdot: SVGCircleElement | null;
  x: number;
  y: number;
  circle: SVGCircleElement;
}

/** mutable weight/bias state in exact integer units [-20, 20]. */
export interface NetworkParams {
  weights: Record<string, number>;
  biases: Record<string, number>;
}

/** controller for updating the rendered network SVG. */
export interface NetworkView {
  updateWeights: (evalResult: EvalResult) => void;
  showRow: (rowIdx: number | null, evalResult: EvalResult) => void;
}

function clampUnit(value: number): number {
  return Math.max(
    MIN_WEIGHT_UNIT,
    Math.min(MAX_WEIGHT_UNIT, Math.round(value)),
  );
}

function svgEl<K extends keyof SVGElementTagNameMap>(
  tag: K,
  attrs: Record<string, string | number>,
  parent?: Element,
): SVGElementTagNameMap[K] {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    node.setAttribute(k, String(v));
  }
  if (parent) {
    parent.appendChild(node);
  }
  return node;
}

function boxesOverlap(a: Box, b: Box): boolean {
  return a[0] < b[2] && b[0] < a[2] && a[1] < b[3] && b[1] < a[3];
}

function placeLabel(
  ax: number,
  ay: number,
  bx: number,
  by: number,
  ts: readonly number[],
  width: number,
  taken: Box[],
): [number, number] {
  const len = Math.hypot(bx - ax, by - ay) || 1;
  const nx = (by - ay) / len;
  const ny = -(bx - ax) / len;
  const pref = ny <= 0 ? 12 : -12;

  let bestX = (ax + bx) / 2;
  let bestY = (ay + by) / 2;
  let bestBox: Box = [
    bestX - width / 2,
    bestY - 15,
    bestX + width / 2,
    bestY + 6,
  ];
  let bestHits = Number.POSITIVE_INFINITY;

  for (const t of ts) {
    for (const off of [pref, -pref]) {
      const x = ax + (bx - ax) * t + nx * off;
      const y = ay + (by - ay) * t + ny * off;
      const box: Box = [x - width / 2 - 3, y - 15, x + width / 2 + 3, y + 6];
      const hitCount = taken.filter((other) => boxesOverlap(other, box)).length;
      if (hitCount < bestHits) {
        bestX = x;
        bestY = y;
        bestBox = box;
        bestHits = hitCount;
      }
      if (hitCount === 0) {
        taken.push(bestBox);
        return [bestX, bestY];
      }
    }
  }
  taken.push(bestBox);
  return [bestX, bestY];
}

function computePositions(level: Level): {
  positions: Record<string, [number, number]>;
  height: number;
} {
  const width = 630;
  const height = Math.max(...level.layers) >= 3 ? 460 : 380;
  const cols = level.names.length;
  const positions: Record<string, [number, number]> = {};

  level.names.forEach((col, colIdx) => {
    const x = 90 + ((width - 180) * colIdx) / Math.max(1, cols - 1);
    col.forEach((name, rowIdx) => {
      const y =
        col.length === 1
          ? height / 2 + 20
          : 90 + ((height - 160) * rowIdx) / (col.length - 1);
      positions[name] = [x, y];
    });
  });

  return { positions, height };
}

function wireKnob(
  target: Element,
  group: Element,
  isEditable: () => boolean,
  getUnit: () => number,
  setUnit: (unit: number) => void,
  onChange: () => void,
): void {
  target.addEventListener('pointerdown', (event) => {
    const ptr = event as PointerEvent;
    ptr.preventDefault();
    if (!isEditable()) {
      return;
    }
    target.setPointerCapture(ptr.pointerId);
    const startY = ptr.clientY;
    const startUnit = getUnit();
    group.classList.add('drag');

    const onMove = (moveEvent: Event): void => {
      const mv = moveEvent as PointerEvent;
      const deltaUnits = (startY - mv.clientY) / PX_PER_STEP;
      const next = clampUnit(startUnit + deltaUnits);
      if (next !== getUnit()) {
        setUnit(next);
        onChange();
      }
    };
    const onUp = (): void => {
      group.classList.remove('drag');
      target.removeEventListener('pointermove', onMove);
      target.removeEventListener('pointerup', onUp);
      target.removeEventListener('pointercancel', onUp);
    };
    target.addEventListener('pointermove', onMove);
    target.addEventListener('pointerup', onUp);
    target.addEventListener('pointercancel', onUp);
  });

  target.addEventListener('keydown', (event) => {
    if (!isEditable()) {
      return;
    }
    const keyEvent = event as KeyboardEvent;
    let delta = 0;
    if (keyEvent.key === 'ArrowUp' || keyEvent.key === 'ArrowRight') {
      delta = 1;
    } else if (keyEvent.key === 'ArrowDown' || keyEvent.key === 'ArrowLeft') {
      delta = -1;
    }
    if (delta !== 0) {
      keyEvent.preventDefault();
      const next = clampUnit(getUnit() + delta);
      if (next !== getUnit()) {
        setUnit(next);
        onChange();
      }
    }
  });
}

/**
 * builds the interactive SVG network for a level and returns update handles.
 *
 * @param svg target SVG element to populate.
 * @param level puzzle level specification.
 * @param params mutable integer weight/bias state.
 * @param isEditable returns true while the player is allowed to edit weights.
 * @param onChange callback invoked whenever any weight or bias changes.
 * @returns NetworkView controller for live updates and row tracing.
 */
export function mountNetwork(
  svg: SVGSVGElement,
  level: Level,
  params: NetworkParams,
  isEditable: () => boolean,
  onChange: () => void,
): NetworkView {
  svg.replaceChildren();
  const { positions, height } = computePositions(level);
  svg.setAttribute('viewBox', `0 0 630 ${height}`);

  const edges: Record<string, EdgeRef> = {};
  const biasNodes: Record<string, BiasNodeRef> = {};
  const valNodes: Record<string, ValNodeRef> = {};
  const taken: Box[] = [];

  const edgeLayer = svgEl('g', {}, svg);
  const labelLayer = svgEl('g', {}, svg);

  for (const [name, [x, y]] of Object.entries(positions)) {
    taken.push([x - 30, y - 30, x + 30, y + 30]);
    if (name.startsWith('h')) {
      taken.push([x - 66, y - 50, x + 66, y - 28]);
    } else {
      taken.push([x - 26, y - 50, x + 26, y - 28]);
    }
    if (name in params.biases) {
      taken.push([x - 38, y + 30, x + 38, y + 50]);
    }
  }

  for (const key of level.weightKeys) {
    const [from = '', to = ''] = key.split('-');
    const pA = positions[from];
    const pB = positions[to];
    if (!pA || !pB) {
      continue;
    }
    const [ax, ay] = pA;
    const [bx, by] = pB;
    const group = svgEl('g', { class: 'edge' }, edgeLayer);
    const d = `M${ax},${ay} L${bx},${by}`;
    const hl = svgEl('path', { d, class: 'edge-hl' }, group);
    const vis = svgEl('path', { d, class: 'edge-vis' }, group);
    const hit = svgEl(
      'path',
      {
        d,
        class: 'edge-hit',
        tabindex: 0,
        role: 'slider',
        'aria-label': `weight ${from} to ${to}`,
        'aria-valuemin': -1,
        'aria-valuemax': 1,
      },
      group,
    );
    const [lx, ly] = placeLabel(
      ax,
      ay,
      bx,
      by,
      [0.3, 0.22, 0.38, 0.46, 0.16, 0.54, 0.62],
      48,
      taken,
    );
    const lbl = svgEl(
      'text',
      { x: lx, y: ly, class: 'lbl', 'text-anchor': 'middle' },
      labelLayer,
    );
    const [cx, cy] = placeLabel(
      ax,
      ay,
      bx,
      by,
      [0.74, 0.66, 0.8, 0.6, 0.86],
      40,
      taken,
    );
    const clbl = svgEl(
      'text',
      { x: cx, y: cy, class: 'clbl', 'text-anchor': 'middle' },
      labelLayer,
    );

    wireKnob(
      hit,
      group,
      isEditable,
      () => params.weights[key] ?? 0,
      (unit) => {
        params.weights[key] = unit;
      },
      onChange,
    );
    edges[key] = { vis, hl, hit, lbl, clbl, group, from };
  }

  for (const [name, [x, y]] of Object.entries(positions)) {
    const hasBias = name in params.biases;
    const isHidden = name.startsWith('h');
    const group = svgEl('g', { class: hasBias ? 'node bias' : 'node' }, svg);
    const circle = svgEl(
      'circle',
      { cx: x, cy: y, r: isHidden ? 27 : 24 },
      group,
    );
    const nameEl = svgEl(
      'text',
      {
        x,
        y: isHidden ? y - 11 : y,
        class: isHidden ? 'name small' : 'name',
      },
      group,
    );
    nameEl.textContent = name;

    let gdot: SVGCircleElement | null = null;
    if (isHidden) {
      svgEl(
        'path',
        {
          d: `M${x - 15},${y + 11} L${x},${y + 11} L${x + 13},${y - 2}`,
          class: 'glyph',
        },
        group,
      );
      gdot = svgEl(
        'circle',
        { cx: x, cy: y + 11, r: 3.5, class: 'gdot', visibility: 'hidden' },
        group,
      );
    }

    const val = svgEl('text', { x, y: y - 34, class: 'val' }, group);
    const dead = isHidden
      ? svgEl('text', { x, y: y + 62, class: 'dead' }, group)
      : null;
    valNodes[name] = { val, dead, group, gdot, x, y, circle };

    if (hasBias) {
      group.setAttribute('tabindex', '0');
      group.setAttribute('role', 'slider');
      group.setAttribute('aria-label', `bias of ${name}`);
      const bt = svgEl('text', { x, y: y + 44, class: 'b' }, group);
      wireKnob(
        group,
        group,
        isEditable,
        () => params.biases[name] ?? 0,
        (unit) => {
          params.biases[name] = unit;
        },
        onChange,
      );
      biasNodes[name] = { bt, group };
    }
  }

  const hiddenNames = level.hasHidden ? (level.names[1] ?? []) : [];

  function updateWeights(evalResult: EvalResult): void {
    for (const [key, ref] of Object.entries(edges)) {
      const val = unitToFloat(params.weights[key] ?? 0);
      const col =
        val > 0 ? 'var(--pos)' : val < 0 ? 'var(--neg)' : 'var(--muted)';
      const strokeW = 1.5 + 7 * Math.abs(val);
      ref.vis.setAttribute('stroke', col);
      ref.vis.setAttribute('stroke-width', String(strokeW));
      ref.vis.setAttribute('stroke-dasharray', val === 0 ? '4 5' : 'none');
      ref.hl.setAttribute('stroke-width', String(strokeW + 12));
      ref.lbl.textContent = fmtSigned(val);
      ref.lbl.setAttribute('fill', col);
      ref.hit.setAttribute('aria-valuenow', val.toFixed(2));
    }

    for (const [name, ref] of Object.entries(biasNodes)) {
      const val = unitToFloat(params.biases[name] ?? 0);
      ref.bt.textContent = `b ${fmtSigned(val)}`;
      ref.group.setAttribute('aria-valuenow', val.toFixed(2));
    }

    // mark hidden neurons whose ReLU output is 0 on every input row.
    hiddenNames.forEach((hName, hIdx) => {
      const vRef = valNodes[hName];
      if (!vRef || !vRef.dead) {
        return;
      }
      const touched =
        (params.biases[hName] ?? 0) !== 0 ||
        (level.names[0] ?? []).some(
          (src) => (params.weights[`${src}-${hName}`] ?? 0) !== 0,
        );
      const allZero =
        evalResult.hiddenAUnits !== null &&
        evalResult.hiddenAUnits.every((row) => (row[hIdx] ?? 0) === 0);
      const isDead = touched && allZero;
      vRef.dead.textContent = isDead ? 'dead: 0 on every input' : '';
      vRef.group.classList.toggle('isdead', isDead);
    });
  }

  function showRow(rowIdx: number | null, evalResult: EvalResult): void {
    const activations: Record<string, number> = {};
    const preRelu: Record<string, number> = {};

    if (rowIdx !== null) {
      const inputRow = level.inputs[rowIdx] ?? [];
      (level.names[0] ?? []).forEach((name, idx) => {
        activations[name] = inputRow[idx] ?? 0;
      });
      if (evalResult.hiddenZUnits && evalResult.hiddenAUnits) {
        const zRow = evalResult.hiddenZUnits[rowIdx] ?? [];
        const aRow = evalResult.hiddenAUnits[rowIdx] ?? [];
        hiddenNames.forEach((hName, hIdx) => {
          preRelu[hName] = (zRow[hIdx] ?? 0) * UNIT_SINGLE_LAYER;
          activations[hName] = (aRow[hIdx] ?? 0) * UNIT_SINGLE_LAYER;
        });
      }
      const outName = level.names[level.names.length - 1]?.[0] ?? 'y';
      activations[outName] =
        (evalResult.outputsUnits[rowIdx] ?? 0) * level.outputUnit;
    }

    for (const [key, ref] of Object.entries(edges)) {
      if (rowIdx === null) {
        ref.clbl.textContent = '';
        ref.group.classList.remove('faded');
        continue;
      }
      const contrib =
        unitToFloat(params.weights[key] ?? 0) * (activations[ref.from] ?? 0);
      const zero = Math.abs(contrib) < 1e-9;
      ref.clbl.textContent = zero ? '' : fmtSigned(contrib);
      ref.group.classList.toggle('faded', zero);
    }

    for (const [name, vRef] of Object.entries(valNodes)) {
      if (rowIdx === null) {
        vRef.val.textContent = '';
        vRef.circle.style.fill = '';
        if (vRef.gdot) {
          vRef.gdot.setAttribute('visibility', 'hidden');
        }
        continue;
      }
      const a = activations[name] ?? 0;
      if (name.startsWith('h')) {
        const z = preRelu[name] ?? 0;
        vRef.val.textContent = `z ${z.toFixed(2)} → ${a.toFixed(2)}`;
        if (vRef.gdot) {
          const dx = Math.max(-15, Math.min(13, z * 10));
          vRef.gdot.setAttribute('cx', String(vRef.x + dx));
          vRef.gdot.setAttribute('cy', String(vRef.y + 11 - Math.max(0, dx)));
          vRef.gdot.setAttribute('visibility', 'visible');
          vRef.gdot.classList.toggle('clamped', z < 0);
        }
      } else {
        vRef.val.textContent = a.toFixed(2);
      }
      const strength = Math.min(1, Math.abs(a));
      const colorVar = a < 0 ? 'var(--neg)' : 'var(--pos)';
      vRef.circle.style.fill = `color-mix(in srgb, ${colorVar} ${Math.round(
        strength * 45,
      )}%, var(--surface))`;
    }
  }

  return { updateWeights, showRow };
}
