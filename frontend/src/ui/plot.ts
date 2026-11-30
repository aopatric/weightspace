/**
 * decision-boundary canvas plot (1D curve, 2D color map, rotatable 3D cube).
 */

import type { EvalResult } from '../engine';
import type { Level } from '../levels';
import { unitToFloat } from './format';
import type { NetworkParams } from './network';

type Rgb = [number, number, number];
type Vec3 = [number, number, number];

interface HitPoint {
  rowIdx: number;
  x: number;
  y: number;
}

interface Cache1D {
  kind: '1d';
  xs: number[];
  ys: number[];
}

interface Cache2D {
  kind: '2d';
  res: number;
  vals: Float32Array;
  lo: number;
  hi: number;
}

interface Cache3D {
  kind: '3d';
  grid: number;
  bands: number;
  inside: Int8Array;
  lo: number;
  hi: number;
  surface: Vec3[][];
}

type PlotCache = Cache1D | Cache2D | Cache3D;

/** controller for recomputing and redrawing the decision-boundary plot. */
export interface PlotView {
  recompute: (evalResult: EvalResult) => void;
  draw: (activeRow: number | null, evalResult: EvalResult) => void;
  destroy: () => void;
}

function readToken(name: string): string {
  return getComputedStyle(document.documentElement)
    .getPropertyValue(name)
    .trim();
}

function hexToRgb(hex: string): Rgb {
  let clean = hex.trim().replace('#', '');
  if (clean.length === 3) {
    clean = clean
      .split('')
      .map((c) => c + c)
      .join('');
  }
  const num = Number.parseInt(clean, 16);
  return [(num >> 16) & 255, (num >> 8) & 255, num & 255];
}

function mixRgb(a: Rgb, b: Rgb, t: number): Rgb {
  return [
    Math.round(a[0] * (1 - t) + b[0] * t),
    Math.round(a[1] * (1 - t) + b[1] * t),
    Math.round(a[2] * (1 - t) + b[2] * t),
  ];
}

/** continuous float forward pass over [0, 1]^d for plotting smooth regions. */
function evalContinuous(
  level: Level,
  params: NetworkParams,
  point: readonly number[],
): number {
  const inputNames = level.names[0] ?? [];
  if (!level.hasHidden) {
    const outName = level.names[1]?.[0] ?? 'y';
    let sum = unitToFloat(params.biases[outName] ?? 0);
    for (let i = 0; i < inputNames.length; i += 1) {
      const w = unitToFloat(params.weights[`${inputNames[i]}-${outName}`] ?? 0);
      sum += (point[i] ?? 0) * w;
    }
    return sum;
  }

  const hiddenNames = level.names[1] ?? [];
  const outName = level.names[2]?.[0] ?? 'y';
  let outSum = unitToFloat(params.biases[outName] ?? 0);
  for (const hName of hiddenNames) {
    let z = unitToFloat(params.biases[hName] ?? 0);
    for (let i = 0; i < inputNames.length; i += 1) {
      const w = unitToFloat(params.weights[`${inputNames[i]}-${hName}`] ?? 0);
      z += (point[i] ?? 0) * w;
    }
    if (z > 0) {
      outSum += z * unitToFloat(params.weights[`${hName}-${outName}`] ?? 0);
    }
  }
  return outSum;
}

/** extracts the y=0 decision surface inside [0, 1]^3 via marching tetrahedra. */
function buildZeroSurface(level: Level, params: NetworkParams): Vec3[][] {
  const n = 16;
  const vCount = n + 1;
  const vals = new Float32Array(vCount * vCount * vCount);
  const coord = (k: number): number => k / n;

  for (let a = 0; a < vCount; a += 1) {
    for (let b = 0; b < vCount; b += 1) {
      for (let c = 0; c < vCount; c += 1) {
        vals[(a * vCount + b) * vCount + c] = evalContinuous(level, params, [
          coord(a),
          coord(b),
          coord(c),
        ]);
      }
    }
  }

  const offsets: readonly Vec3[] = [
    [0, 0, 0],
    [1, 0, 0],
    [1, 1, 0],
    [0, 1, 0],
    [0, 0, 1],
    [1, 0, 1],
    [1, 1, 1],
    [0, 1, 1],
  ];
  const tets: readonly [number, number, number, number][] = [
    [0, 5, 1, 6],
    [0, 1, 2, 6],
    [0, 2, 3, 6],
    [0, 3, 7, 6],
    [0, 7, 4, 6],
    [0, 4, 5, 6],
  ];

  const polys: Vec3[][] = [];
  for (let a = 0; a < n; a += 1) {
    for (let b = 0; b < n; b += 1) {
      for (let c = 0; c < n; c += 1) {
        const pts: Vec3[] = offsets.map(([i, j, k]) => [
          coord(a + i),
          coord(b + j),
          coord(c + k),
        ]);
        const v8 = offsets.map(
          ([i, j, k]) =>
            vals[((a + i) * vCount + (b + j)) * vCount + (c + k)] ?? 0,
        );
        if (v8.every((v) => v > 0) || v8.every((v) => v <= 0)) {
          continue;
        }
        for (const tet of tets) {
          const posIdx = tet.filter((idx) => (v8[idx] ?? 0) > 0);
          const negIdx = tet.filter((idx) => (v8[idx] ?? 0) <= 0);
          if (posIdx.length === 0 || negIdx.length === 0) {
            continue;
          }
          const cut = (i: number, j: number): Vec3 => {
            const vi = v8[i] ?? 0;
            const vj = v8[j] ?? 0;
            const f = vi / (vi - vj);
            const pi = pts[i] ?? [0, 0, 0];
            const pj = pts[j] ?? [0, 0, 0];
            return [
              pi[0] + (pj[0] - pi[0]) * f,
              pi[1] + (pj[1] - pi[1]) * f,
              pi[2] + (pj[2] - pi[2]) * f,
            ];
          };
          const p0 = posIdx[0];
          const n0 = negIdx[0];
          if (p0 === undefined || n0 === undefined) {
            continue;
          }
          if (posIdx.length === 1) {
            polys.push(negIdx.map((j) => cut(p0, j)));
          } else if (negIdx.length === 1) {
            polys.push(posIdx.map((i) => cut(i, n0)));
          } else {
            const p1 = posIdx[1] ?? p0;
            const n1 = negIdx[1] ?? n0;
            polys.push([cut(p0, n0), cut(p1, n0), cut(p1, n1), cut(p0, n1)]);
          }
        }
      }
    }
  }
  return polys;
}

/** returns the help caption describing the plot for a given input dimension. */
export function plotCaption(numInputs: number): string {
  const pts =
    'Dots are the truth-table inputs: filled wants 1, hollow wants 0; ' +
    'a teal ring is right, rust is wrong. Hover a dot to see its inputs; ' +
    'click to pin it.';
  if (numInputs === 1) {
    return `The line is the network's output as x1 slides from 0 to 1. Above the dashed line it answers 1. ${pts}`;
  }
  if (numInputs === 2) {
    return `Teal areas answer 1, rust areas answer 0, and the dotted line is the boundary between them. ${pts}`;
  }
  return `The teal shading fills the space where the network answers 1. Drag to rotate. ${pts}`;
}

/**
 * mounts the decision-boundary canvas plot and interaction handlers.
 *
 * @param canvas target canvas element.
 * @param cbarEl colorbar wrapper element.
 * @param cbloEl low-value label element.
 * @param cbhiEl high-value label element.
 * @param level active puzzle level.
 * @param params mutable integer weight/bias state.
 * @param onHover callback when hovering a plotted truth-table point.
 * @param onPin callback when clicking a plotted truth-table point.
 * @returns PlotView controller.
 */
export function mountPlot(
  canvas: HTMLCanvasElement,
  cbarEl: HTMLElement | null,
  cbloEl: HTMLElement | null,
  cbhiEl: HTMLElement | null,
  level: Level,
  params: NetworkParams,
  onHover: (rowIdx: number | null) => void,
  onPin: (rowIdx: number) => void,
): PlotView {
  const ctx = canvas.getContext('2d');
  let size = 0;
  let yaw = -0.75;
  let pitch = 0.45;
  let dragging = false;
  let hoverRow: number | null = null;
  let hits: HitPoint[] = [];
  let cache: PlotCache | null = null;
  let lastEval: EvalResult | null = null;
  let lastActive: number | null = null;

  const numInputs = level.layers[0] ?? 1;

  function resize(): boolean {
    const next = Math.max(160, Math.round(canvas.clientWidth || 300));
    if (next === size && canvas.width > 0) {
      return false;
    }
    const dpr = window.devicePixelRatio || 1;
    size = next;
    canvas.width = next * dpr;
    canvas.height = next * dpr;
    ctx?.setTransform(dpr, 0, 0, dpr, 0, 0);
    return true;
  }

  function pointAt(ev: MouseEvent | PointerEvent): number | null {
    const scale = size / (canvas.clientWidth || size);
    const mx = ev.offsetX * scale;
    const my = ev.offsetY * scale;
    let best: number | null = null;
    let bestDist = 14;
    for (const hit of hits) {
      const dist = Math.hypot(hit.x - mx, hit.y - my);
      if (dist < bestDist) {
        bestDist = dist;
        best = hit.rowIdx;
      }
    }
    return best;
  }

  const handleMove = (ev: PointerEvent): void => {
    if (dragging) {
      return;
    }
    const row = pointAt(ev);
    if (row === hoverRow) {
      return;
    }
    hoverRow = row;
    canvas.style.cursor = row !== null ? 'pointer' : '';
    onHover(row);
  };

  const handleLeave = (): void => {
    if (hoverRow === null) {
      return;
    }
    hoverRow = null;
    canvas.style.cursor = '';
    onHover(null);
  };

  canvas.addEventListener('pointermove', handleMove);
  canvas.addEventListener('pointerleave', handleLeave);

  if (numInputs !== 3) {
    canvas.addEventListener('click', (ev) => {
      const row = pointAt(ev);
      if (row !== null) {
        onPin(row);
      }
    });
  } else {
    canvas.classList.add('rot');
    canvas.addEventListener('pointerdown', (ev) => {
      canvas.setPointerCapture(ev.pointerId);
      const startX = ev.clientX;
      const startY = ev.clientY;
      const startYaw = yaw;
      const startPitch = pitch;
      let moved = false;

      const onDrag = (mv: PointerEvent): void => {
        if (
          !moved &&
          Math.hypot(mv.clientX - startX, mv.clientY - startY) < 4
        ) {
          return;
        }
        moved = true;
        dragging = true;
        hoverRow = null;
        canvas.style.cursor = 'grabbing';
        yaw = startYaw + (mv.clientX - startX) * 0.01;
        pitch = Math.max(
          -1.3,
          Math.min(1.3, startPitch + (mv.clientY - startY) * 0.01),
        );
        if (lastEval) {
          draw(lastActive, lastEval);
        }
      };

      const onUp = (up: PointerEvent): void => {
        canvas.removeEventListener('pointermove', onDrag);
        canvas.removeEventListener('pointerup', onUp);
        canvas.removeEventListener('pointercancel', onUp);
        dragging = false;
        canvas.style.cursor = '';
        if (!moved && up.type === 'pointerup') {
          const row = pointAt(up);
          if (row !== null) {
            onPin(row);
          }
        }
      };

      canvas.addEventListener('pointermove', onDrag);
      canvas.addEventListener('pointerup', onUp);
      canvas.addEventListener('pointercancel', onUp);
    });
  }

  resize();
  const ro = new ResizeObserver(() => {
    if (resize() && lastEval) {
      draw(lastActive, lastEval);
    }
  });
  ro.observe(canvas);

  function rowRange(evalResult: EvalResult): [number, number] {
    let lo = 0;
    let hi = 0;
    for (const outUnits of evalResult.outputsUnits) {
      const y = outUnits * level.outputUnit;
      if (y < lo) {
        lo = y;
      }
      if (y > hi) {
        hi = y;
      }
    }
    return [lo, hi];
  }

  function recompute(evalResult: EvalResult): void {
    lastEval = evalResult;
    if (numInputs === 1) {
      const xs: number[] = [];
      const ys: number[] = [];
      for (let k = 0; k <= 120; k += 1) {
        const x = k / 120;
        xs.push(x);
        ys.push(evalContinuous(level, params, [x]));
      }
      cache = { kind: '1d', xs, ys };
      return;
    }

    if (numInputs === 2) {
      const res = 75;
      const vals = new Float32Array(res * res);
      let [lo, hi] = rowRange(evalResult);
      for (let r = 0; r < res; r += 1) {
        for (let c = 0; c < res; c += 1) {
          const x1 = (c + 0.5) / res;
          const x2 = 1 - (r + 0.5) / res;
          const y = evalContinuous(level, params, [x1, x2]);
          vals[r * res + c] = y;
          if (y < lo) {
            lo = y;
          }
          if (y > hi) {
            hi = y;
          }
        }
      }
      cache = { kind: '2d', res, vals, lo, hi };
      return;
    }

    const grid = 22;
    const bands = 7;
    const vals = new Float32Array(grid * grid * grid);
    const inside = new Int8Array(grid * grid * grid);
    let [lo, hi] = rowRange(evalResult);

    for (let a = 0; a < grid; a += 1) {
      for (let b = 0; b < grid; b += 1) {
        for (let c = 0; c < grid; c += 1) {
          const y = evalContinuous(level, params, [
            (a + 0.5) / grid,
            (b + 0.5) / grid,
            (c + 0.5) / grid,
          ]);
          vals[(a * grid + b) * grid + c] = y;
          if (y > hi) {
            hi = y;
          }
          if (y < lo) {
            lo = y;
          }
        }
      }
    }

    for (let k = 0; k < vals.length; k += 1) {
      const y = vals[k] ?? 0;
      if (y > 0 && hi > 0) {
        inside[k] = 1 + Math.min(bands - 1, Math.floor((y / hi) * bands));
      } else if (y < 0 && lo < 0) {
        inside[k] = -(1 + Math.min(bands - 1, Math.floor((y / lo) * bands)));
      } else {
        inside[k] = 0;
      }
    }

    cache = {
      kind: '3d',
      grid,
      bands,
      inside,
      lo,
      hi,
      surface: buildZeroSurface(level, params),
    };
  }

  function drawTip(activeRow: number | null, evalResult: EvalResult): void {
    if (!ctx) {
      return;
    }
    const r = hoverRow !== null ? hoverRow : activeRow;
    if (r === null) {
      return;
    }
    const hit = hits.find((h) => h.rowIdx === r);
    if (!hit) {
      return;
    }
    const inputRow = level.inputs[r] ?? [];
    const target = level.targets[r] ?? 0;
    const pred = evalResult.predictions[r] ?? 0;
    const outVal = (evalResult.outputsUnits[r] ?? 0) * level.outputUnit;
    const ok = pred === target;

    const l1 = `${(level.names[0] ?? []).join(' ')} = ${inputRow.join(' ')}`;
    const l2 = `wants ${target} · out ${outVal.toFixed(2)} ${ok ? '✓' : '✗'}`;
    ctx.font = `12px ${readToken('--mono')}`;
    const boxW =
      Math.max(ctx.measureText(l1).width, ctx.measureText(l2).width) + 16;
    const boxH = 40;
    let bx = hit.x + 14;
    let by = hit.y - boxH - 10;
    if (bx + boxW > size - 4) {
      bx = hit.x - boxW - 14;
    }
    if (by < 4) {
      by = hit.y + 14;
    }
    bx = Math.max(4, bx);
    by = Math.min(size - boxH - 4, by);

    ctx.fillStyle = readToken('--surface');
    ctx.strokeStyle = readToken('--fg');
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.roundRect(bx, by, boxW, boxH, 4);
    ctx.fill();
    ctx.stroke();

    ctx.textAlign = 'left';
    ctx.fillStyle = readToken('--fg');
    ctx.fillText(l1, bx + 8, by + 16);
    ctx.fillStyle = ok ? readToken('--pos') : readToken('--neg');
    ctx.fillText(l2, bx + 8, by + 32);
  }

  function draw(activeRow: number | null, evalResult: EvalResult): void {
    lastActive = activeRow;
    lastEval = evalResult;
    if (!ctx || !cache) {
      return;
    }

    if (cbarEl) {
      cbarEl.hidden = cache.kind === '1d';
      if (cache.kind !== '1d' && cbloEl && cbhiEl) {
        cbloEl.textContent = `low ${cache.lo.toFixed(2)}`;
        cbhiEl.textContent = `high ${cache.hi.toFixed(2)}`;
      }
    }

    const bg = hexToRgb(readToken('--bg'));
    const pos = hexToRgb(readToken('--pos'));
    const neg = hexToRgb(readToken('--neg'));
    const fg = readToken('--fg');
    const muted = readToken('--muted');
    const line = readToken('--line');
    const accent = readToken('--accent');
    const mono = readToken('--mono');

    ctx.clearRect(0, 0, size, size);
    ctx.fillStyle = `rgb(${bg[0]},${bg[1]},${bg[2]})`;
    ctx.fillRect(0, 0, size, size);
    ctx.font = `12px ${mono}`;

    const pad = 36;
    const w = size - pad - 18;
    const top = 16;
    const h = size - pad - top - 4;
    const sx = (v: number): number => pad + v * w;
    const sy = (v: number): number => top + (1 - v) * h;
    hits = [];

    const drawPoint = (
      px: number,
      py: number,
      want: number,
      ok: boolean,
      isActive: boolean,
      rowIdx: number,
    ): void => {
      hits.push({ rowIdx, x: px, y: py });
      ctx.beginPath();
      ctx.arc(px, py, 7, 0, Math.PI * 2);
      ctx.fillStyle = want ? fg : `rgb(${bg[0]},${bg[1]},${bg[2]})`;
      ctx.fill();
      ctx.lineWidth = 2.5;
      ctx.strokeStyle = ok
        ? `rgb(${pos[0]},${pos[1]},${pos[2]})`
        : `rgb(${neg[0]},${neg[1]},${neg[2]})`;
      ctx.stroke();
      if (isActive) {
        ctx.beginPath();
        ctx.arc(px, py, 12, 0, Math.PI * 2);
        ctx.lineWidth = 2;
        ctx.strokeStyle = accent;
        ctx.stroke();
      }
    };

    const drawAxes2d = (xLabel: string, yLabel: string): void => {
      ctx.strokeStyle = line;
      ctx.lineWidth = 1;
      ctx.strokeRect(pad, top, w, h);
      ctx.fillStyle = muted;
      ctx.textAlign = 'center';
      for (const v of [0, 1]) {
        ctx.fillText(String(v), sx(v), top + h + 20);
      }
      ctx.fillText(xLabel, pad + w / 2, top + h + 22);
      ctx.save();
      ctx.translate(10, top + h / 2);
      ctx.rotate(-Math.PI / 2);
      ctx.fillText(yLabel, 0, 0);
      ctx.restore();
    };

    if (cache.kind === '1d') {
      const maxAbs = Math.max(0.5, ...cache.ys.map((v) => Math.abs(v))) * 1.15;
      const yy = (v: number): number => top + ((maxAbs - v) / (2 * maxAbs)) * h;
      ctx.fillStyle = `rgba(${pos[0]},${pos[1]},${pos[2]},0.12)`;
      ctx.fillRect(pad, top, w, yy(0) - top);
      ctx.fillStyle = `rgba(${neg[0]},${neg[1]},${neg[2]},0.10)`;
      ctx.fillRect(pad, yy(0), w, top + h - yy(0));
      ctx.setLineDash([4, 4]);
      ctx.strokeStyle = muted;
      ctx.beginPath();
      ctx.moveTo(pad, yy(0));
      ctx.lineTo(pad + w, yy(0));
      ctx.stroke();
      ctx.setLineDash([]);

      ctx.strokeStyle = accent;
      ctx.lineWidth = 3;
      ctx.beginPath();
      cache.xs.forEach((x, idx) => {
        const py = yy(cache?.kind === '1d' ? (cache.ys[idx] ?? 0) : 0);
        if (idx === 0) {
          ctx.moveTo(sx(x), py);
        } else {
          ctx.lineTo(sx(x), py);
        }
      });
      ctx.stroke();
      drawAxes2d('x1', 'output');
      ctx.fillStyle = muted;
      ctx.textAlign = 'left';
      ctx.fillText('answers 1', pad + 6, top + 14);
      ctx.fillText('answers 0', pad + 6, top + h - 6);

      level.inputs.forEach((row, r) => {
        const target = level.targets[r] ?? 0;
        const out = (evalResult.outputsUnits[r] ?? 0) * level.outputUnit;
        drawPoint(
          sx(row[0] ?? 0),
          yy(out),
          target,
          evalResult.predictions[r] === target,
          r === activeRow,
          r,
        );
      });
      drawTip(activeRow, evalResult);
      return;
    }

    if (cache.kind === '2d') {
      const { res, vals, lo, hi } = cache;
      const off = document.createElement('canvas');
      off.width = res;
      off.height = res;
      const oc = off.getContext('2d');
      if (oc) {
        const img = oc.createImageData(res, res);
        for (let k = 0; k < res * res; k += 1) {
          const y = vals[k] ?? 0;
          const frac = y > 0 ? (hi > 0 ? y / hi : 0) : lo < 0 ? y / lo : 0;
          const blend = 0.04 + 0.78 * Math.pow(frac, 0.8);
          const col = mixRgb(bg, y > 0 ? pos : neg, blend);
          img.data[k * 4] = col[0];
          img.data[k * 4 + 1] = col[1];
          img.data[k * 4 + 2] = col[2];
          img.data[k * 4 + 3] = 255;
        }
        oc.putImageData(img, 0, 0);
        ctx.imageSmoothingEnabled = true;
        ctx.drawImage(off, pad, top, w, h);
      }

      ctx.fillStyle = fg;
      const cw = w / res;
      const ch = h / res;
      for (let r = 0; r < res; r += 1) {
        for (let c = 0; c < res; c += 1) {
          const v = vals[r * res + c] ?? 0;
          if (c + 1 < res && v > 0 !== (vals[r * res + c + 1] ?? 0) > 0) {
            ctx.fillRect(
              pad + (c + 1) * cw - 1,
              top + (r + 0.5) * ch - 1,
              2,
              2,
            );
          }
          if (r + 1 < res && v > 0 !== (vals[(r + 1) * res + c] ?? 0) > 0) {
            ctx.fillRect(
              pad + (c + 0.5) * cw - 1,
              top + (r + 1) * ch - 1,
              2,
              2,
            );
          }
        }
      }

      drawAxes2d('x1', 'x2');
      ctx.fillStyle = muted;
      ctx.textAlign = 'right';
      for (const v of [0, 1]) {
        ctx.fillText(String(v), pad - 11, sy(v) + 4);
      }
      level.inputs.forEach((row, r) => {
        const target = level.targets[r] ?? 0;
        drawPoint(
          sx(row[0] ?? 0),
          sy(row[1] ?? 0),
          target,
          evalResult.predictions[r] === target,
          r === activeRow,
          r,
        );
      });
      drawTip(activeRow, evalResult);
      return;
    }

    // 3D rotatable cube.
    const cx = size / 2 - 6;
    const cy = size / 2 + 12;
    const sc = size * 0.38;
    const cyw = Math.cos(yaw);
    const syw = Math.sin(yaw);
    const cp = Math.cos(pitch);
    const sp = Math.sin(pitch);

    const project = ([a, b, c]: Vec3): Vec3 => {
      const X = a - 0.5;
      const Y = c - 0.5;
      const Z = b - 0.5;
      const X1 = X * cyw - Z * syw;
      const Z1 = X * syw + Z * cyw;
      const Y2 = Y * cp - Z1 * sp;
      const Z2 = Y * sp + Z1 * cp;
      return [cx + X1 * sc, cy - Y2 * sc, Z2];
    };

    const cube: readonly Vec3[] = [
      [0, 0, 0],
      [1, 0, 0],
      [1, 1, 0],
      [0, 1, 0],
      [0, 0, 1],
      [1, 0, 1],
      [1, 1, 1],
      [0, 1, 1],
    ];
    const cubeEdges: readonly [number, number][] = [
      [0, 1],
      [1, 2],
      [2, 3],
      [3, 0],
      [4, 5],
      [5, 6],
      [6, 7],
      [7, 4],
      [0, 4],
      [1, 5],
      [2, 6],
      [3, 7],
    ];
    ctx.strokeStyle = line;
    ctx.lineWidth = 1.2;
    for (const [a, b] of cubeEdges) {
      const p = project(cube[a] ?? [0, 0, 0]);
      const q = project(cube[b] ?? [0, 0, 0]);
      ctx.beginPath();
      ctx.moveTo(p[0], p[1]);
      ctx.lineTo(q[0], q[1]);
      ctx.stroke();
    }

    const { grid, inside, bands, surface } = cache;
    const origin = project([0, 0, 0]);
    const facing = (
      [
        [1, 0, 0],
        [0, 1, 0],
        [0, 0, 1],
      ] as Vec3[]
    ).map((e) => Math.abs(project(e)[2] - origin[2]));
    const majorAxis = facing.indexOf(Math.max(...facing));
    const otherAxes = [0, 1, 2].filter((k) => k !== majorAxis);
    const i1 = otherAxes[0] ?? 0;
    const i2 = otherAxes[1] ?? 1;

    const atGrid = (u: number, v: number, wIdx: number): Vec3 => {
      const out: Vec3 = [0, 0, 0];
      out[majorAxis] = wIdx;
      out[i1] = u;
      out[i2] = v;
      return out;
    };
    const toCoord = (idx: Vec3): Vec3 => [
      idx[0] / grid,
      idx[1] / grid,
      idx[2] / grid,
    ];

    const slices: { wIdx: number; depth: number }[] = [];
    for (let wIdx = 0; wIdx < grid; wIdx += 1) {
      const mid = toCoord(atGrid(grid / 2, grid / 2, wIdx + 0.5));
      slices.push({ wIdx, depth: project(mid)[2] });
    }
    slices.sort((p, q) => p.depth - q.depth);

    for (const { wIdx } of slices) {
      for (let band = -bands; band <= bands; band += 1) {
        if (band === 0) {
          continue;
        }
        const frac = Math.abs(band) / bands;
        const base = band > 0 ? pos : neg;
        ctx.fillStyle = `rgba(${base[0]},${base[1]},${base[2]},${(
          0.03 +
          0.24 * frac * frac
        ).toFixed(3)})`;
        ctx.beginPath();
        let any = false;
        for (let u = 0; u < grid; u += 1) {
          for (let v = 0; v < grid; v += 1) {
            const [a, b, c] = atGrid(u, v, wIdx);
            if (inside[(a * grid + b) * grid + c] !== band) {
              continue;
            }
            any = true;
            const corners = (
              [
                [u, v],
                [u + 1, v],
                [u + 1, v + 1],
                [u, v + 1],
              ] as [number, number][]
            ).map(([uu, vv]) => project(toCoord(atGrid(uu, vv, wIdx + 0.5))));
            const c0 = corners[0];
            if (!c0) {
              continue;
            }
            ctx.moveTo(c0[0], c0[1]);
            for (let k = 1; k < corners.length; k += 1) {
              const ck = corners[k];
              if (ck) {
                ctx.lineTo(ck[0], ck[1]);
              }
            }
            ctx.closePath();
          }
        }
        if (any) {
          ctx.fill('nonzero');
        }
      }
    }

    if (surface.length > 0) {
      ctx.beginPath();
      for (const poly of surface) {
        let proj = poly.map(project);
        let area = 0;
        for (let k = 0; k < proj.length; k += 1) {
          const a = proj[k];
          const b = proj[(k + 1) % proj.length];
          if (a && b) {
            area += a[0] * b[1] - b[0] * a[1];
          }
        }
        if (area < 0) {
          proj = proj.reverse();
        }
        const p0 = proj[0];
        if (!p0) {
          continue;
        }
        ctx.moveTo(p0[0], p0[1]);
        for (let k = 1; k < proj.length; k += 1) {
          const pk = proj[k];
          if (pk) {
            ctx.lineTo(pk[0], pk[1]);
          }
        }
        ctx.closePath();
      }
      const darkBg = bg[0] + bg[1] + bg[2] < 300;
      const fgRgb = hexToRgb(fg);
      ctx.fillStyle = `rgba(${fgRgb[0]},${fgRgb[1]},${fgRgb[2]},${
        darkBg ? 0.22 : 0.32
      })`;
      ctx.fill('nonzero');
    }

    ctx.font = `11px ${mono}`;
    ctx.fillStyle = muted;
    ctx.textAlign = 'center';
    ctx.fillText(
      '000',
      origin[0],
      origin[1] + (project([0, 0, -0.3])[1] > origin[1] ? 20 : -14),
    );

    const gx = size - 48;
    const gy = 48;
    const gl = 26;
    ctx.beginPath();
    ctx.arc(gx, gy, 42, 0, Math.PI * 2);
    ctx.fillStyle = readToken('--surface');
    ctx.fill();
    ctx.strokeStyle = line;
    ctx.lineWidth = 1;
    ctx.stroke();

    const axisDefs: readonly [string, Vec3, string][] = [
      ['x1', [1, 0, 0], '--ax1'],
      ['x2', [0, 1, 0], '--ax2'],
      ['x3', [0, 0, 1], '--ax3'],
    ];
    const axes = axisDefs
      .map(([label, vec, token]) => {
        const q = project(vec);
        return {
          label,
          col: readToken(token),
          dx: (q[0] - origin[0]) / sc,
          dy: (q[1] - origin[1]) / sc,
          dz: q[2] - origin[2],
        };
      })
      .sort((p, q) => q.dz - p.dz);

    for (const axis of axes) {
      const ex = gx + axis.dx * gl;
      const ey = gy + axis.dy * gl;
      ctx.globalAlpha = axis.dz > 0.15 ? 0.55 : 1;
      ctx.strokeStyle = axis.col;
      ctx.lineWidth = 2.5;
      ctx.lineCap = 'round';
      ctx.beginPath();
      ctx.moveTo(gx, gy);
      ctx.lineTo(ex, ey);
      ctx.stroke();
      const len = Math.hypot(axis.dx, axis.dy) || 1;
      ctx.fillStyle = axis.col;
      ctx.font = `bold 12px ${mono}`;
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillText(
        axis.label,
        ex + (axis.dx / len) * 10,
        ey + (axis.dy / len) * 9,
      );
      ctx.textBaseline = 'alphabetic';
      ctx.globalAlpha = 1;
      ctx.lineCap = 'butt';
    }
    ctx.fillStyle = muted;
    ctx.beginPath();
    ctx.arc(gx, gy, 2.5, 0, Math.PI * 2);
    ctx.fill();

    const ordered = level.inputs
      .map((row, r) => ({
        target: level.targets[r] ?? 0,
        rowIdx: r,
        proj: project([row[0] ?? 0, row[1] ?? 0, row[2] ?? 0]),
      }))
      .sort((a, b) => b.proj[2] - a.proj[2]);

    for (const item of ordered) {
      drawPoint(
        item.proj[0],
        item.proj[1],
        item.target,
        evalResult.predictions[item.rowIdx] === item.target,
        item.rowIdx === activeRow,
        item.rowIdx,
      );
    }
    drawTip(activeRow, evalResult);
  }

  return {
    recompute,
    draw,
    destroy: () => ro.disconnect(),
  };
}
