"""Software rasterizer for pose dumps written by dump_pose.cjs.

Evidence type: Cubism Core offline render (Core-evaluated meshes, rasterized
here). Not a Cubism Editor capture and not web playback.

Follows the official Cubism Web framework (SDK 5-r.5) rules where they apply:
- drawables in Core render order; invisible drawables (dynamic IsVisible bit)
  are skipped;
- texture premultiplied at load (8-bit, like createImageBitmap premultiply),
  bilinear LINEAR/CLAMP_TO_EDGE sampling, v flipped (row = (1 - v) * H);
- fragment = tex * multiply, then screen, then * opacity (premultiplied);
- clipping mask = 1 - prod(1 - mask texture alpha), from the mask drawables'
  meshes regardless of their visibility or opacity; inverted masks use 1 - mask;
- culling (non double-sided drawables) drops clockwise-in-model-space triangles;
- blending: normal = ONE, ONE_MINUS_SRC_ALPHA; additive = rgb += src.rgb;
  multiplicative = rgb = src.rgb * dst.rgb + dst.rgb * (1 - src.a); alpha
  unchanged for the last two.
Approximations: float accumulation (no per-draw 8-bit framebuffer rounding),
full-resolution masks (the web default uses a smaller mask atlas), no MSAA,
offscreen groups and Cubism 5.3 advanced blend modes drawn as normal (warned).
Within one drawable each pixel takes the last covering triangle, so a mesh
folding over itself is drawn once instead of twice.

Used by preview.py for offline model evaluation."""
from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

EPS = 1e-6


@dataclass(frozen=True)
class View:
    """Output pixel grid: canvas px (x, y) -> ((x - x0) * scale, (y - y0) * scale)."""
    x0: float
    y0: float
    width: int
    height: int
    scale: float

    @staticmethod
    def make(canvas: dict, scale: float = 1.0, crop: tuple[float, float, float, float] | None = None, supersample: int = 1) -> "View":
        x0, y0, x1, y1 = crop if crop else (0.0, 0.0, float(canvas["width"]), float(canvas["height"]))
        if not (x1 > x0 and y1 > y0 and scale > 0 and supersample >= 1):
            raise ValueError("Invalid crop/scale/supersample")
        s = scale * supersample
        return View(x0, y0, max(1, round((x1 - x0) * scale)) * supersample, max(1, round((y1 - y0) * scale)) * supersample, s)


def load_dump(path: str | Path) -> dict:
    dump = json.loads(Path(path).read_text(encoding="utf-8"))
    if dump.get("schema") != "pose-dump/1":
        raise ValueError(f"{path}: not a pose-dump/1 file")
    return dump


class Atlases:
    """Premultiplied float32 textures, loaded lazily by texture index."""

    def __init__(self, paths: list[str]):
        self.paths = paths
        self._cache: dict[int, np.ndarray] = {}

    def __getitem__(self, index: int) -> np.ndarray:
        if index < 0 or index >= len(self.paths):
            raise ValueError(f'Invalid texture index {index}')
        if index not in self._cache:
            rgba = np.asarray(Image.open(self.paths[index]).convert("RGBA"), dtype=np.float32)
            a = rgba[..., 3:4]
            rgba[..., :3] = np.round(rgba[..., :3] * a / 255.0)  # 8-bit premultiply, as uploaded by the web viewer
            self._cache[index] = rgba / 255.0
        return self._cache[index]


def sample_bilinear(tex: np.ndarray, u: np.ndarray, v: np.ndarray) -> np.ndarray:
    h, w = tex.shape[:2]
    x = u * w - 0.5
    y = (1.0 - v) * h - 0.5
    xf, yf = np.floor(x), np.floor(y)
    fx, fy = (x - xf)[:, None].astype(np.float32), (y - yf)[:, None].astype(np.float32)
    xi, yi = xf.astype(np.int64), yf.astype(np.int64)
    x0, x1 = np.clip(xi, 0, w - 1), np.clip(xi + 1, 0, w - 1)
    y0, y1 = np.clip(yi, 0, h - 1), np.clip(yi + 1, 0, h - 1)
    top = tex[y0, x0] * (1 - fx) + tex[y0, x1] * fx
    bottom = tex[y1, x0] * (1 - fx) + tex[y1, x1] * fx
    return top * (1 - fy) + bottom * fy


def rasterize(xy: np.ndarray, indices: np.ndarray, uv: np.ndarray, view: View, cull: bool):
    """Return (rows, cols, u, v) of pixel centers covered by the mesh, in view pixels."""
    pts = xy.reshape(-1, 2).astype(np.float64)
    px = (pts[:, 0] - view.x0) * view.scale
    py = (pts[:, 1] - view.y0) * view.scale
    if px.size == 0 or indices.size == 0:
        return None
    bx0 = max(0, int(np.ceil(px.min() - 0.5)))
    by0 = max(0, int(np.ceil(py.min() - 0.5)))
    bx1 = min(view.width - 1, int(np.floor(px.max() - 0.5)))
    by1 = min(view.height - 1, int(np.floor(py.max() - 0.5)))
    if bx1 < bx0 or by1 < by0:
        return None
    tri_buf = np.full((by1 - by0 + 1, bx1 - bx0 + 1), -1, dtype=np.int32)
    wb_buf = np.zeros(tri_buf.shape, dtype=np.float64)
    wc_buf = np.zeros(tri_buf.shape, dtype=np.float64)
    tris = indices.reshape(-1, 3)
    for t, (ia, ib, ic) in enumerate(tris):
        ax, ay, bx, by, cx, cy = px[ia], py[ia], px[ib], py[ib], px[ic], py[ic]
        area = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)  # image space (y down)
        if abs(area) < 1e-12:
            continue
        if cull and area > 0:  # clockwise in model space (y up) = back face for frontFace(CCW)
            continue
        j0 = max(bx0, int(np.ceil(min(ax, bx, cx) - 0.5)))
        j1 = min(bx1, int(np.floor(max(ax, bx, cx) - 0.5)))
        i0 = max(by0, int(np.ceil(min(ay, by, cy) - 0.5)))
        i1 = min(by1, int(np.floor(max(ay, by, cy) - 0.5)))
        if j1 < j0 or i1 < i0:
            continue
        gx = (np.arange(j0, j1 + 1) + 0.5)[None, :] - ax
        gy = (np.arange(i0, i1 + 1) + 0.5)[:, None] - ay
        wb = (gx * (cy - ay) - gy * (cx - ax)) / area
        wc = ((bx - ax) * gy - (by - ay) * gx) / area
        inside = (wb >= -EPS) & (wc >= -EPS) & (wb + wc <= 1 + EPS)
        if not inside.any():
            continue
        sl = (slice(i0 - by0, i1 - by0 + 1), slice(j0 - bx0, j1 - bx0 + 1))
        tri_buf[sl][inside] = t
        wb_buf[sl][inside] = wb[inside]
        wc_buf[sl][inside] = wc[inside]
    rows, cols = np.nonzero(tri_buf >= 0)
    if rows.size == 0:
        return None
    t = tri_buf[rows, cols]
    wb, wc = wb_buf[rows, cols], wc_buf[rows, cols]
    wa = 1.0 - wb - wc
    uvs = uv.reshape(-1, 2).astype(np.float64)
    a, b, c = tris[t, 0], tris[t, 1], tris[t, 2]
    u = wa * uvs[a, 0] + wb * uvs[b, 0] + wc * uvs[c, 0]
    v = wa * uvs[a, 1] + wb * uvs[b, 1] + wc * uvs[c, 1]
    return rows + by0, cols + bx0, u, v


def render(dump: dict, pose: dict, atlases: Atlases, view: View, warnings: list[str] | None = None) -> np.ndarray:
    """Render one pose; returns premultiplied float32 RGBA (H, W, 4) in view pixels."""
    warnings = warnings if warnings is not None else []
    out = np.zeros((view.height, view.width, 4), dtype=np.float32)
    statics = dump["drawables"]
    dyn = pose["drawables"]
    mask_cache: dict[int, tuple | None] = {}

    def mesh(i: int):
        if i not in mask_cache:
            s = statics[i]
            mask_cache[i] = rasterize(np.asarray(dyn[i]["xy"]), np.asarray(s["indices"], dtype=np.int64),
                                      np.asarray(s["uv"]), view, s["culling"])
        return mask_cache[i]

    for i in sorted(range(len(statics)), key=lambda k: dyn[k]["render_order"]):
        s, d = statics[i], dyn[i]
        if not d["visible"] or d["opacity"] <= 0:
            continue
        hit = mesh(i)
        if hit is None:
            continue
        rows, cols, u, v = hit
        src = sample_bilinear(atlases[s["texture"]], u, v)
        mul = np.asarray(d["multiply"][:3], dtype=np.float32)
        scr = np.asarray(d["screen"][:3], dtype=np.float32)
        if not np.all(mul == 1):
            src[:, :3] *= mul
        if np.any(scr != 0):
            src[:, :3] = src[:, :3] + scr * src[:, 3:4] - src[:, :3] * scr
        src *= np.float32(d["opacity"])
        if s["masks"]:
            keep = np.ones((view.height, view.width), dtype=np.float32)
            for m in s["masks"]:
                mh = mesh(m)
                if mh is None:
                    continue
                mr, mc, mu, mv = mh
                keep[mr, mc] *= 1.0 - sample_bilinear(atlases[statics[m]["texture"]], mu, mv)[:, 3]
            clip = 1.0 - keep[rows, cols]
            src *= (1.0 - clip if s["inverted_mask"] else clip)[:, None]
        dst = out[rows, cols]
        blend = s["blend"]
        if blend == "additive":
            dst[:, :3] += src[:, :3]
        elif blend == "multiplicative":
            dst[:, :3] = src[:, :3] * dst[:, :3] + dst[:, :3] * (1.0 - src[:, 3:4])
        else:
            if blend != "normal":
                warnings.append(f"{s['id']}: blend {blend} drawn as normal")
            dst = src + dst * (1.0 - src[:, 3:4])
        out[rows, cols] = dst
    return np.clip(out, 0.0, 1.0, out=out)


def downsample(img: np.ndarray, factor: int) -> np.ndarray:
    if factor == 1:
        return img
    h, w = img.shape[0] // factor, img.shape[1] // factor
    return img[: h * factor, : w * factor].reshape(h, factor, w, factor, 4).mean(axis=(1, 3))


def to_transparent(premul: np.ndarray) -> Image.Image:
    a = premul[..., 3:4]
    rgb = np.where(a > 0, premul[..., :3] / np.maximum(a, 1e-8), 0.0)
    rgba = np.concatenate([rgb, a], axis=-1)
    return Image.fromarray(np.round(np.clip(rgba, 0, 1) * 255).astype(np.uint8), "RGBA")


def to_background(premul: np.ndarray, color=(1.0, 1.0, 1.0)) -> Image.Image:
    rgb = premul[..., :3] + (1.0 - premul[..., 3:4]) * np.asarray(color, dtype=np.float32)
    return Image.fromarray(np.round(np.clip(rgb, 0, 1) * 255).astype(np.uint8), "RGB")


def render_pose_image(dump: dict, pose: dict, atlases: Atlases, scale=1.0, crop=None, supersample=1, warnings=None) -> np.ndarray:
    view = View.make(dump["canvas"], scale, crop, supersample)
    return downsample(render(dump, pose, atlases, view, warnings), supersample)


def parse_crop(text: str | None):
    if not text:
        return None
    parts = [float(x) for x in text.split(",")]
    if len(parts) != 4:
        raise argparse.ArgumentTypeError("crop must be x0,y0,x1,y1 in canvas pixels")
    return tuple(parts)
