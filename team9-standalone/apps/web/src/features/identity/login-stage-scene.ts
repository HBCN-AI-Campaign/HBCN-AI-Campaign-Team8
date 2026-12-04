// Decorative scene beside the sign-in form. Two filings are read from top to bottom; every pair of
// fields sends its value across the gap, and the comparison settles where the two meet.
// It carries no case data and nothing here is read by the form.
import {palette} from '../../theme.ts';

export type Verdict = 'match' | 'differs';
/** Rows compared across the two front sheets: height on the page, value length on each side, outcome. */
export const fields: ReadonlyArray<{v: number; left: number; right: number; verdict: Verdict}> = [
  {v: .36, left: .34, right: .34, verdict: 'match'},
  {v: .47, left: .26, right: .26, verdict: 'match'},
  {v: .58, left: .38, right: .22, verdict: 'differs'},
  {v: .69, left: .30, right: .30, verdict: 'match'},
];
const verdictText: Record<Verdict, string> = {match: '一致', differs: '有差异'};

/** Seconds. The loop reads both sheets, holds every outcome, then clears for the next pass. */
export const loopSeconds = 9.6;
/** Every comparison settled and nothing moving: the frame shown when motion is reduced. */
export const restClock = 7;
/** The sheets, the stamp and the signature arrive once; the loop starts afterwards. */
export const introSeconds = 1.5;
const scan = {from: .12, to: .93, seconds: 4.4};
const clearAt = 8.2;
const clearSeconds = .7;
const meetAfter = 1.05;

const clamp = (value: number) => Math.min(1, Math.max(0, value));
const ease = (value: number) => {const t = clamp(value); return t * t * (3 - 2 * t);};

export interface RowFrame {
  /** 0–1: the field has been read on both sheets. */
  lock: number;
  /** 0–1: how far the two values have travelled toward each other. */
  travel: number;
  /** 0–1 while the meeting point flashes, otherwise 0. */
  flash: number;
  /** 0–1: the outcome is shown. */
  verdict: number;
}
export interface StageFrame {scanV: number; scanAlpha: number; rows: RowFrame[]}

/** Pure timeline: the state of the scan line and of each compared row at a moment of the loop. */
export function stageFrame(clock: number): StageFrame {
  const time = ((clock % loopSeconds) + loopSeconds) % loopSeconds;
  const kept = 1 - clamp((time - clearAt) / clearSeconds);
  return {
    scanV: scan.from + (scan.to - scan.from) * clamp(time / scan.seconds),
    scanAlpha: time >= scan.seconds ? 0 : Math.min(clamp(time / .25), clamp((scan.seconds - time) / .3)),
    rows: fields.map(field => {
      const since = time - scan.seconds * (field.v - scan.from) / (scan.to - scan.from);
      const met = since - meetAfter;
      return {lock: clamp(since / .2) * kept, travel: ease((since - .1) / (meetAfter - .1)), flash: met > 0 && met < .45 ? met / .45 : 0, verdict: clamp(met / .3) * kept};
    }),
  };
}

type Point = readonly [number, number, number];
type Spot = readonly [number, number];
interface Sheet {side: -1 | 1; depth: number; x: number; y: number; z: number}
export interface StageView {width: number; height: number; ratio: number; yaw: number; pitch: number}

// World units. Both stacks turn toward the gap, so each sheet's inner edge sits further back.
// The left stack stands a little higher than the right, and each stack rises toward the back.
const paper = {width: 2.6, height: 3.68};
const turn = {cos: Math.cos(.62), sin: Math.sin(.62)};
const camera = 16;
const sceneCentreY = .7;
const stackDepth = 4;
const sheets: Sheet[] = ([-1, 1] as const).flatMap(side => Array.from({length: stackDepth + 1}, (_, index) => {
  const depth = stackDepth - index;
  return {side, depth, x: side * (2.9 + depth * .2), y: .05 - side * .4 + depth * .34, z: -depth * .5};
}));
const fronts = sheets.filter(sheet => sheet.depth === 0);

/** A point on a sheet: `across` runs from the outer edge (0) to the edge facing the gap (1), `down` from top to bottom. */
function place(sheet: Sheet, across: number, down: number): Point {
  const offset = (across - .5) * paper.width;
  return [sheet.x - sheet.side * offset * turn.cos, sheet.y + (.5 - down) * paper.height, sheet.z - offset * turn.sin];
}

const valueBox = {from: .40, to: .90, half: .03};
const cableSteps = 40;
/** One hanging line per compared row, from the left value to the right one, sampled once. */
const cables: Point[][] = fields.map((field, row) => {
  const [start, end] = [place(fronts[0], valueBox.to, field.v), place(fronts[1], valueBox.to, field.v)];
  const drop = (.42 + .16 * row) * 4 / 3;
  const reach = (end[0] - start[0]) * .28;
  const guides: Point[] = [start, [start[0] + reach, start[1] - drop, start[2] + 1.5], [end[0] - reach, end[1] - drop, end[2] + 1.5], end];
  return Array.from({length: cableSteps + 1}, (_, step) => {
    const t = step / cableSteps, s = 1 - t;
    const weights = [s * s * s, 3 * s * s * t, 3 * s * t * t, t * t * t];
    return [0, 1, 2].map(axis => guides.reduce((sum, guide, index) => sum + guide[axis] * weights[index], 0)) as unknown as Point;
  });
});

const ink = palette.text;
const red = palette.primary;
const hairline = palette.border;
const quiet = '#8a8d8f';
const fontFamily = '"Helvetica Neue", Helvetica, Arial, "PingFang SC", "Microsoft YaHei", sans-serif';
function tint(hex: string, alpha: number) {
  const value = Number.parseInt(hex.slice(1), 16);
  return `rgba(${value >> 16}, ${(value >> 8) & 255}, ${value & 255}, ${alpha})`;
}

/**
 * Paints one frame in CSS pixels. `intro` is seconds since the scene appeared (Infinity once settled),
 * `clock` is the loop time. The caller owns the canvas size, the pixel ratio transform and the timing.
 */
export function drawStage(ctx: CanvasRenderingContext2D, view: StageView, intro: number, clock: number): void {
  const {width, height, ratio} = view;
  const unit = Math.min(width / 9.9, height / 7, 140);
  const weight = (pixels: number) => Math.max(1, pixels * unit / 80);
  const yaw = {cos: Math.cos(view.yaw), sin: Math.sin(view.yaw)};
  const pitch = {cos: Math.cos(view.pitch), sin: Math.sin(view.pitch)};
  const project = ([x, worldY, z]: Point): Spot => {
    const y = worldY - sceneCentreY;
    const depth = z * yaw.cos - x * yaw.sin;
    const scale = unit * camera / (camera - (y * pitch.sin + depth * pitch.cos));
    return [width / 2 + (x * yaw.cos + z * yaw.sin) * scale, height / 2 - (y * pitch.cos - depth * pitch.sin) * scale];
  };
  const trace = (spots: readonly Spot[], close = true) => {
    ctx.beginPath();
    spots.forEach(([x, y], index) => index ? ctx.lineTo(x, y) : ctx.moveTo(x, y));
    if (close) ctx.closePath();
  };
  const glow = (colour: string | null, blur = 0) => {ctx.shadowColor = colour ?? 'transparent'; ctx.shadowBlur = blur * ratio; ctx.shadowOffsetY = 0;};
  const frame = stageFrame(clock);

  ctx.clearRect(0, 0, width, height);
  ctx.lineJoin = 'round';
  ctx.lineCap = 'butt';

  for (const base of sheets) {
    const shown = ease((intro - (stackDepth - base.depth) * .06 - (base.side > 0 ? .06 : 0)) / .7);
    if (shown <= 0) continue;
    const sheet = {...base, y: base.y - (1 - shown) * .35, z: base.z - (1 - shown) * 2.4};
    const spot = (across: number, down: number) => project(place(sheet, across, down));
    const bar = (from: number, to: number, down: number, colour: string, pixels: number) => {
      trace([spot(from, down), spot(to, down)], false);
      ctx.strokeStyle = colour; ctx.lineWidth = weight(pixels); ctx.stroke();
    };
    // Sheets further back fade toward the stage so the front pair carries the reading.
    ctx.globalAlpha = shown * (1 - base.depth * .15);
    trace([spot(0, 0), spot(1, 0), spot(1, 1), spot(0, 1)]);
    ctx.shadowColor = tint(ink, base.depth ? .07 : .16); ctx.shadowBlur = (base.depth ? 12 : 36) * ratio; ctx.shadowOffsetY = (base.depth ? 4 : 16) * ratio;
    ctx.fillStyle = palette.surface; ctx.fill();
    glow(null);
    ctx.strokeStyle = hairline; ctx.lineWidth = 1; ctx.stroke();
    if (base.depth) {bar(.10, .52, .04, hairline, 2); continue;}
    ctx.globalAlpha = shown;

    // Letterhead, opening lines, then the fields the review compares.
    bar(.10, .46, .085, ink, 3);
    bar(.10, .30, .125, hairline, 2);
    bar(.10, .90, .165, hairline, 1);
    bar(.10, .90, .205, hairline, 2);
    bar(.10, .84, .235, hairline, 2);
    bar(.10, .56, .265, hairline, 2);
    fields.forEach((field, row) => {
      const read = frame.rows[row].lock;
      const box = [spot(valueBox.from, field.v - valueBox.half), spot(valueBox.to, field.v - valueBox.half), spot(valueBox.to, field.v + valueBox.half), spot(valueBox.from, field.v + valueBox.half)];
      const value = valueBox.from + .04 + (base.side < 0 ? field.left : field.right);
      bar(.10, .30, field.v, hairline, 2);
      trace(box); ctx.strokeStyle = hairline; ctx.lineWidth = 1; ctx.stroke();
      bar(valueBox.from + .04, value, field.v, quiet, 2.5);
      if (read <= 0) return;
      ctx.globalAlpha = shown * read;
      trace(box); ctx.strokeStyle = ink; ctx.lineWidth = 1; ctx.stroke();
      bar(valueBox.from + .04, value, field.v, ink, 2.5);
      ctx.globalAlpha = shown;
    });
    bar(.10, .42, .80, hairline, 2);
    bar(.10, .34, .835, hairline, 2);

    if (base.side < 0) {
      // Company chop, pressed onto the page once.
      const pressed = ease((intro - 1) / .3);
      if (pressed > 0) {
        const radius = .3 * (1.35 - .35 * pressed);
        const ring = (size: number, points: number, inner = size) => Array.from({length: points}, (_, index) => {
          const angle = index / points * Math.PI * 2 - Math.PI / 2, reach = index % 2 ? inner : size;
          return spot(.68 + Math.cos(angle) * reach / paper.width, .855 + Math.sin(angle) * reach / paper.height);
        });
        ctx.globalAlpha = shown * pressed * .9;
        ctx.strokeStyle = red; ctx.fillStyle = red;
        trace(ring(radius, 48)); ctx.lineWidth = weight(2); ctx.stroke();
        trace(ring(radius * .8, 48)); ctx.lineWidth = 1; ctx.stroke();
        trace(ring(radius * .42, 10, radius * .17)); ctx.fill();
      }
    } else {
      // Signature, written left to right as the page arrives.
      const written = ease((intro - .9) / .6);
      if (written > 0) {
        const points = Math.max(2, Math.round(96 * written));
        const stroke = Array.from({length: points}, (_, index) => {
          // Cursive loops that shrink toward the end of the name.
          const s = index / (points - 1) * written, turnOfPen = 17 * s + .3;
          const x = s - .5 + .085 * Math.sin(turnOfPen), y = (.15 * (1 - s) ** 1.3 + .025) * Math.cos(turnOfPen) - .02 + .04 * s;
          return spot(.68 - x / paper.width, .845 - y / paper.height);
        });
        bar(.92, .44, .9, hairline, 1);
        ctx.lineCap = 'round';
        trace(stroke, false); ctx.strokeStyle = ink; ctx.lineWidth = weight(1.4); ctx.stroke();
        ctx.lineCap = 'butt';
      }
    }
  }

  // The reading line passes down both front sheets, trailing a little light.
  if (frame.scanAlpha > 0 && intro >= introSeconds) for (const sheet of fronts) {
    const spot = (across: number, down: number) => project(place(sheet, across, down));
    const from = Math.max(0, frame.scanV - .14);
    const [topA, topB, lineA, lineB] = [spot(0, from), spot(1, from), spot(0, frame.scanV), spot(1, frame.scanV)];
    const trail = ctx.createLinearGradient((topA[0] + topB[0]) / 2, (topA[1] + topB[1]) / 2, (lineA[0] + lineB[0]) / 2, (lineA[1] + lineB[1]) / 2);
    trail.addColorStop(0, tint(red, 0)); trail.addColorStop(1, tint(red, .18));
    ctx.globalAlpha = frame.scanAlpha;
    trace([topA, topB, lineB, lineA]); ctx.fillStyle = trail; ctx.fill();
    trace([spot(-.04, frame.scanV), spot(1.04, frame.scanV)], false);
    glow(tint(red, .75), 14); ctx.strokeStyle = red; ctx.lineWidth = weight(1.5); ctx.stroke(); glow(null);
  }

  const strung = ease((intro - .95) / .5);
  if (strung > 0) {
    const chip = unit < 44 ? 11 : 12;
    ctx.font = `${chip}px ${fontFamily}`;
    ctx.textBaseline = 'middle';
    cables.forEach((cable, row) => {
      const path = cable.map(project);
      const state = frame.rows[row];
      const along = (position: number): Spot => {
        const index = Math.min(cableSteps - 1, Math.floor(position * cableSteps)), part = position * cableSteps - index;
        return [path[index][0] + (path[index + 1][0] - path[index][0]) * part, path[index][1] + (path[index + 1][1] - path[index][1]) * part];
      };
      const span = (from: number, to: number) => {
        const inside = path.filter((_, index) => index > from * cableSteps && index < to * cableSteps);
        trace([along(from), ...inside, along(to)], false);
      };
      // The line is strung from both sheets toward the middle, and darkens once its pair is compared.
      for (const [from, to] of [[0, strung / 2], [1 - strung / 2, 1]]) {
        ctx.globalAlpha = 1; span(from, to); ctx.strokeStyle = hairline; ctx.lineWidth = 1; ctx.stroke();
        if (state.verdict > 0) {ctx.globalAlpha = state.verdict; span(from, to); ctx.strokeStyle = quiet; ctx.stroke();}
      }
      for (const end of [0, 1]) {
        const [x, y] = path[end * cableSteps], size = weight(5);
        ctx.globalAlpha = 1; ctx.fillStyle = state.lock > 0 ? ink : hairline; ctx.fillRect(x - size / 2, y - size / 2, size, size);
      }
      if (intro < introSeconds) return;

      if (state.travel > 0 && state.travel < 1) for (const direction of [1, -1]) {
        const head = direction > 0 ? state.travel / 2 : 1 - state.travel / 2;
        for (let slice = 0; slice < 6; slice++) {
          const [from, to] = [head - direction * .2 * (1 - slice / 6), head - direction * .2 * (1 - (slice + 1) / 6)].map(clamp);
          ctx.globalAlpha = ((slice + 1) / 6) ** 2;
          span(Math.min(from, to), Math.max(from, to)); ctx.strokeStyle = red; ctx.lineWidth = weight(2.2); ctx.stroke();
        }
        const [x, y] = along(head);
        ctx.globalAlpha = 1; glow(tint(red, .8), 16);
        ctx.beginPath(); ctx.arc(x, y, weight(3), 0, Math.PI * 2); ctx.fillStyle = red; ctx.fill(); glow(null);
      }

      const [x, y] = path[cableSteps / 2];
      if (state.flash > 0) {
        const size = 10 + 30 * ease(state.flash);
        ctx.globalAlpha = 1 - state.flash;
        ctx.strokeStyle = red; ctx.lineWidth = 1.5; ctx.strokeRect(x - size / 2, y - size / 2, size, size);
      }
      if (state.verdict > 0) {
        // Outcome in the workbench's own form: an 8px mark and a word.
        const verdict = fields[row].verdict, label = verdictText[verdict];
        const tone = verdict === 'match' ? palette.success : palette.warning;
        const text = ctx.measureText(label).width, chipWidth = text + 34, mark = 8 * ease(state.verdict);
        ctx.globalAlpha = state.verdict;
        ctx.fillStyle = palette.background; ctx.fillRect(x - chipWidth / 2, y - 12, chipWidth, 24);
        ctx.fillStyle = tone; ctx.fillRect(x - chipWidth / 2 + 14 - mark / 2, y - mark / 2, mark, mark);
        ctx.fillStyle = verdict === 'match' ? ink : tone; ctx.fillText(label, x - chipWidth / 2 + 24, y + .5);
      }
    });
  }
  ctx.globalAlpha = 1;
}
