#!/usr/bin/env node
'use strict';

// Evaluate a local model with an explicitly selected, trusted Cubism Core JS file.
// Called by preview.py. The SDK is supplied by the user.
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const crypto = require('node:crypto');

const CORE = process.argv[5];
const hash = b => crypto.createHash('sha256').update(b).digest('hex');
const ensure = (condition, message) => { if (!condition) throw new Error(message); };
const round = (x, k = 1e4) => Math.round(x * k) / k;

function localRef(directory, ref) {
  ensure(typeof ref === 'string' && !path.isAbsolute(ref), 'Model reference must be local/relative');
  const file = fs.realpathSync(path.resolve(directory, ref)), rel = path.relative(fs.realpathSync(directory), file);
  ensure(rel !== '..' && !rel.startsWith(`..${path.sep}`), 'Model reference escapes export directory');
  return file;
}

async function loadCore() {
  const source = fs.readFileSync(CORE, 'utf8');
  const ctx = vm.createContext({console: {log() {}, warn() {}, error() {}}, setTimeout, clearTimeout, setInterval, clearInterval, atob});
  vm.runInContext(source, ctx, {timeout: 10000});
  for (let i = 0; i < 100; i++) {
    await new Promise(r => setTimeout(r, 50));
    try { if (ctx.Live2DCubismCore.Version.csmGetVersion()) return {core: ctx.Live2DCubismCore, sha256: hash(Buffer.from(source))}; } catch {}
  }
  throw new Error('Cubism Core initialization timed out');
}

// Color/alpha blend names from the Core constants (Cubism 5.3 blend modes).
function blendNames(core) {
  const names = {};
  for (const key of Object.keys(core)) {
    const m = /^ColorBlendType_(\w+)$/.exec(key);
    if (m && typeof core[key] === 'number') names[core[key]] = m[1];
  }
  return names;
}

// Mirrors CubismModel.isBlendModeEnabled + CubismShader_WebGL.setupShaderProgramForDrawable:
// returns 'normal' | 'additive' | 'multiplicative' | 'unsupported:<color>/<alpha>'.
function effectiveBlend(core, d, i, blendModeEnabled, names) {
  const flags = d.constantFlags[i];
  if (!blendModeEnabled) {
    if (core.Utils.hasBlendAdditiveBit(flags)) return 'additive';
    if (core.Utils.hasBlendMultiplicativeBit(flags)) return 'multiplicative';
    return 'normal';
  }
  const color = d.blendModes[i] & 255, alpha = (d.blendModes[i] >> 8) & 255;
  const name = names[color];
  if (name === 'Normal' && alpha === 0) return 'normal';
  if (name === 'AddCompatible') return 'additive';
  if (name === 'MultiplyCompatible') return 'multiplicative';
  return `unsupported:${name ?? color}/${alpha}`;
}

async function main() {
  const usage = 'Usage: node dump_pose.cjs <model3.json> <poses.json> <out.json> <core.js>';
  ensure(process.argv.length === 6, usage);
  const [manifestFile, posesFile, outFile] = process.argv.slice(2,5).map(x => path.resolve(x));
  const manifest = JSON.parse(fs.readFileSync(manifestFile, 'utf8').replace(/^\uFEFF/,''));
  ensure(manifest.Version === 3 && manifest.FileReferences?.Moc, 'Invalid model3 manifest');
  const dir = path.dirname(manifestFile);
  const mocFile = localRef(dir, manifest.FileReferences.Moc);
  const textures = (manifest.FileReferences.Textures ?? []).map(t => localRef(dir, t));
  const poses = JSON.parse(fs.readFileSync(posesFile, 'utf8'));
  ensure(Array.isArray(poses) && poses.length > 0, 'Poses must be a non-empty JSON list');

  const {core, sha256: coreSha} = await loadCore();
  const bytes = fs.readFileSync(mocFile), ab = bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength);
  ensure(core.Moc.prototype.hasMocConsistency(ab) === 1, 'Core rejected MOC consistency');
  const moc = core.Moc.fromArrayBuffer(ab), model = core.Model.fromMoc(moc);
  ensure(model, 'Core could not create model');
  try {
    const c = {...model.canvasinfo}, p = model.parameters, d = model.drawables;
    const toPx = (x, y) => [round(x * c.PixelsPerUnit + c.CanvasOriginX), round(c.CanvasOriginY - y * c.PixelsPerUnit)];
    const names = blendNames(core);
    const offscreenCount = model.offscreens ? model.offscreens.count : 0;
    let blendModeEnabled = offscreenCount > 0;
    if (!blendModeEnabled && d.blendModes) {
      for (let i = 0; i < d.count; i++) {
        const color = names[d.blendModes[i] & 255], alpha = (d.blendModes[i] >> 8) & 255;
        if (!(color === 'Normal' && alpha === 0) && color !== 'AddCompatible' && color !== 'MultiplyCompatible') { blendModeEnabled = true; break; }
      }
    }
    const parameters = Array.from(p.ids, (id, i) => ({id, min: p.minimumValues[i], max: p.maximumValues[i], default: p.defaultValues[i], repeat: p.repeats ? !!p.repeats[i] : false}));
    const drawables = Array.from(d.ids, (id, i) => {
      const flags = d.constantFlags[i];
      return {
        index: i, id,
        texture: d.textureIndices[i],
        uv: Array.from(d.vertexUvs[i], x => round(x, 1e6)),
        indices: Array.from(d.indices[i]),
        masks: Array.from(d.masks[i]),
        inverted_mask: !!core.Utils.hasIsInvertedMaskBit(flags),
        double_sided: !!core.Utils.hasIsDoubleSidedBit(flags),
        culling: !core.Utils.hasIsDoubleSidedBit(flags),
        constant_flags: flags,
        blend_mode_raw: d.blendModes ? d.blendModes[i] : null,
        blend: effectiveBlend(core, d, i, blendModeEnabled, names),
        parent_part: d.parentPartIndices?.[i] >= 0 ? model.parts.ids[d.parentPartIndices[i]] : null,
      };
    });
    const out = {
      schema: 'pose-dump/1',
      evidence: 'Cubism Core offline evaluation (official live2dcubismcore.min.js in node:vm); not a Cubism Editor capture or web playback.',
      created_at: new Date().toISOString(),
      model3: manifestFile, moc: mocFile, moc_sha256: hash(bytes), core_sha256: coreSha,
      core_version: core.Version.csmGetVersion(),
      textures, canvas: {width: c.CanvasWidth, height: c.CanvasHeight, pixels_per_unit: c.PixelsPerUnit, origin_x: c.CanvasOriginX, origin_y: c.CanvasOriginY},
      blend_mode_enabled: blendModeEnabled, offscreen_count: offscreenCount,
      parameters, drawables, poses: [], warnings: [],
    };
    if (offscreenCount > 0) out.warnings.push(`Model has ${offscreenCount} offscreens; their group compositing is not emulated.`);

    for (const pose of poses) {
      ensure(pose && typeof pose.name === 'string' && pose.name, 'Every pose needs a name');
      p.values.set(p.defaultValues);
      const applied = {};
      for (const [id, raw] of Object.entries(pose.params ?? {})) {
        const i = Array.prototype.indexOf.call(p.ids, id);
        ensure(i >= 0, `Pose ${pose.name}: missing parameter ${id}`);
        ensure(Number.isFinite(raw), `Pose ${pose.name}: ${id} is not a finite number`);
        const repeat = p.repeats ? !!p.repeats[i] : false;
        const value = repeat ? raw : Math.min(p.maximumValues[i], Math.max(p.minimumValues[i], raw));
        if (value !== raw) out.warnings.push(`Pose ${pose.name}: ${id}=${raw} clamped to ${value}`);
        p.values[i] = value; applied[id] = value;
      }
      model.update();
      const items = Array.from(d.ids, (_, i) => {
        const v = d.vertexPositions[i], xy = new Array(v.length);
        for (let k = 0; k < v.length; k += 2) { const [x, y] = toPx(v[k], v[k + 1]); xy[k] = x; xy[k + 1] = y; }
        return {
          xy, opacity: round(d.opacities[i], 1e6),
          visible: !!core.Utils.hasIsVisibleBit(d.dynamicFlags[i]),
          render_order: (model.renderOrders ?? d.renderOrders)[i], draw_order: d.drawOrders?.[i] ?? null,
          multiply: Array.from(d.multiplyColors?.subarray(i * 4, i * 4 + 4) ?? [1,1,1,1], x => round(x, 1e6)),
          screen: Array.from(d.screenColors?.subarray(i * 4, i * 4 + 4) ?? [0,0,0,0], x => round(x, 1e6)),
        };
      });
      out.poses.push({name: pose.name, params: applied, drawables: items});
    }

    fs.writeFileSync(outFile, JSON.stringify(out), {flag:'wx'});
    process.stdout.write(`${outFile}: ${out.poses.length} pose(s), ${d.count} drawables, canvas ${c.CanvasWidth}x${c.CanvasHeight}${out.warnings.length ? `, ${out.warnings.length} warning(s)` : ''}\n`);
  } finally {
    model.release(); moc._release?.();
  }
}

main().catch(e => { process.stderr.write(`${e.stack || e}\n`); process.exit(1); });
