"""Convert a per-illustration landmark plan into registered RGBA pieces, in memory."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

from runtime import require


@dataclass
class Piece:
    key: str
    group: str
    x: int
    y: int
    pixels: np.ndarray
    kind: str = "fixed"
    side: str = ""


def box_mask(w, h):
    # Soft boundary, opaque across the actual feature. Plans leave a narrow margin.
    y, x = np.mgrid[:h, :w]
    d = np.minimum(np.minimum(x, w - 1 - x), np.minimum(y, h - 1 - y))
    return np.clip((d + .5) / max(1., min(w, h) * .085), 0., 1.)


def color(rgb):
    require(isinstance(rgb, str) and re.fullmatch(r"#[a-fA-F0-9]{6}", rgb), "Expected #RRGGBB")
    return np.array(list(bytes.fromhex(rgb[1:])), dtype=np.float32)


def matte(image, background, tolerance):
    if background == "keep" or image[:, :, 3].min() < 32:
        return
    if background == "auto":
        corners = image[[0, -1, 0, -1], [0, 0, -1, -1], :3].astype(np.float32)
        bg = np.median(corners, axis=0)
        require(np.max(abs(corners - bg)) <= tolerance,
                "Mixed background. Supply transparent artwork, a precise foreground outline or explicit background.")
    else:
        bg = color(background)
    diff = np.max(np.abs(image[:, :, :3].astype(np.float32) - bg), axis=2)
    _, labels = cv2.connectedComponents((diff <= tolerance).astype(np.uint8))
    # A coat, hair or tie touching a frame edge can share the background colour.
    outer = np.unique(labels[[0, -1, 0, -1], [0, 0, -1, -1]])
    mask = np.isin(labels, outer[outer != 0])
    require(.001 < mask.mean() < .98, "Check background and tolerance, or use explicit 'keep'.")
    image[mask] = 0


def make_lid(w, h, ink, smile, side):
    """A tapered, anti-aliased stroke inside the source orbit, with an outer lash."""
    out = np.zeros((h * 4, w * 4, 4), np.uint8)
    u = np.linspace(-1, 1, 60)
    x = w * 4 * (.5 + (.435 if side == "L" else -.435) * u)
    y = h * 4 * ((.51 + .19 * u**2) if smile else (.69 - .125 * u**2))
    y -= h * .24 * u**5
    thickness = max(2, min(h * .18, w * .105)) * (1 - .89 * u**6) * (1.36 if smile else 1.) * (1 + .38*u)
    pts = np.stack([np.r_[x, x[::-1]], np.r_[y - thickness, (y + thickness)[::-1]]], axis=-1)
    cv2.fillPoly(out, [np.rint(pts).astype(np.int32)], (*map(int, ink), 255))
    for k in (49, 54):
        tip = x[k] + (.31 if side=="L" else -.31)*w
        lash = [[x[k-3],y[k-3]], [tip,y[k]-.32*h], [x[k+2],y[k+2]]]
        cv2.fillPoly(out, [np.int32(lash)], (*map(int,ink),255))
    return cv2.resize(out, (w, h), interpolation=cv2.INTER_AREA)


def oral_cavity(w, h):
    y, x = np.mgrid[:h, :w]
    u = ((x + .5) / w - .5) * 2.12
    v = ((y + .5) / h - .46) * 2.36
    dist = u**2 + (v - .06 + .24 * u**2)**2
    rgba = np.zeros((h, w, 4), dtype=np.uint8)
    rgba[:, :, :3] = [67, 27, 42]
    rgba[dist < .84, :3] = [125, 46, 65]
    rgba[(dist < .83) & (v > .27 + u**2 * .46), :3] = [229, 114, 126]
    rgba[(dist < .80) & (v < -.53 - u**2 * .23), :3] = [255, 242, 231]
    rgba[:, :, 3] = np.clip((1 - dist) * min(w, h) * 85, 0, 255)
    return rgba


def read_art(image: Path, plan: dict, max_side=1800):
    name = plan.get("name", "Avatar")
    require(isinstance(name, str) and re.fullmatch("[A-Za-z][A-Za-z0-9_]{0,45}", name)
            and not re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", name, re.I),
            "Use a short ASCII model name starting with a letter.")
    with Image.open(image) as src:
        require(src.width * src.height <= 64_000_000, "Limit the source to 64 megapixels.")
        im = ImageOps.exif_transpose(src).convert("RGBA")
    im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    W, H = im.size
    canvas = np.asarray(plan["canvas"], dtype=float)
    require(canvas.shape == (2,) and np.isfinite(canvas).all() and np.all(canvas > 0), "Check canvas size")
    require(abs(canvas[0] / canvas[1] * H / W - 1) < .02, "Landmark canvas aspect differs from input.")
    scale = np.array([W, H]) / canvas

    def points(values, label):
        pt = np.array(values, dtype=float)
        require(pt.ndim == 2 and pt.shape[1] == 2 and 1 <= len(pt) <= 512
                and (pt >= 0).all() and (pt <= canvas).all(), f"Invalid {label} coordinates")
        return np.rint(pt * scale).astype(np.int32)
    def box(values, label):
        require(isinstance(values, list) and len(values) == 4, f"Specify {label} as [left,top,right,bottom]")
        l, t, r, b = map(int, points([values[:2], values[2:]], label).flat)
        require(r - l >= 6 and b - t >= 3, f"{label} is too small or reversed.")
        return l, t, r, b
    def polygon(values, label):
        p = points(values, label)
        require(len(p) >= 3 and abs(cv2.contourArea(p)) > 16, f"{label} needs a nonempty polygon")
        return cv2.fillPoly(np.zeros((H, W), np.uint8), [p], 255, lineType=cv2.LINE_AA)

    art = np.array(im)
    tolerance = int(plan.get("tolerance", 16))
    require(1 <= tolerance <= 80, "Background tolerance must be 1..80")
    if "outline" in plan:
        art[:, :, 3] = np.minimum(art[:, :, 3], polygon(plan["outline"], "outline"))
    else:
        matte(art, plan.get("background", "auto"), tolerance)
    original = art.copy()
    head = box(plan["head"], "head")
    l, t, r, b = head
    fw = r - l
    require(fw >= 64 and b - t >= 64, "Face too small. Request a closer portrait.")
    eyes = plan["eyes"]
    require(isinstance(eyes, list) and len(eyes) == 2, "Supply two open eyes in screen order.")
    slots = [box(e["box"], "eye") for e in eyes]
    require(slots[0][2] <= slots[1][0], "Order eyes from screen left to right, without overlap.")
    mouth = box(plan["mouth"], "mouth")
    require(max(c[3] for c in slots) < mouth[1] and mouth[3] <= b, "Check mouth/chin alignment.")
    for a, u, z, v in slots + [mouth]:
        require(l <= (a+z)/2 <= r and t <= (u+v)/2 <= b and (z-a) < fw*.58,
                "Landmark outside head or too wide")
        require((art[u:v, a:z, 3] > 128).mean() > .7, "Feature is outside opaque artwork")
    pieces = []
    patches = []
    occupied = np.zeros((H, W), np.uint8)
    def take(rect, label, custom=None):
        x, y, x1, y1 = rect
        rgba = art[y:y1, x:x1].copy()
        mask = box_mask(x1-x, y1-y)
        if custom is not None:
            mask *= polygon(custom, label)[y:y1, x:x1] / 255.
        require(mask.max() > .5 and (mask > .5).sum() > 10, f"Empty {label}")
        seen = occupied[y:y1, x:x1]
        require(not np.any((mask > .5) & (seen > 0)), f"Overlapping {label} landmark")
        seen[mask > .5] = 255
        rgba[:, :, 3] = np.rint(rgba[:, :, 3] * mask)
        patches.append((rect, mask))
        return rgba

    for side, e, rect in zip(("R", "L"), eyes, slots):
        x, y, x1, y1 = rect
        w, h = x1-x, y1-y
        group = "Eye" + side
        eye = take(rect, group, e.get("outline"))
        ink = eye[:, :, :3].reshape(-1, 3)
        ink = color(e["ink"]) if "ink" in e else ink[np.argmin(ink.astype(float).sum(axis=1))]
        # Separate iris pigment from the eye plate, retaining the original neutral composite.
        i0, j0, i1, j1 = box(e["iris"], "visible iris")
        require(x <= i0 < i1 <= x1 and y <= j0 < j1 <= y1, "Iris must lie inside its eye.")
        ir = eye[j0-y:j1-y, i0-x:i1-x]
        iris = ir.copy()
        yy, xx = np.mgrid[:j1-j0, :i1-i0]
        ring = ((xx+.5)/(i1-i0)*2-1)**2 + ((yy+.5)/(j1-j0)*2-1)**2
        mask = np.clip((1.04-ring)*12, 0, 1)
        if "irisOutline" in e:
            mask = polygon(e["irisOutline"], "iris")[j0:j1, i0:i1] / 255.
        iris[:, :, 3] = np.rint(ir[:, :, 3]*mask)
        require((iris[:, :, 3] > 128).sum() >= 6, "Iris mask is empty")
        white = color(e.get("sclera", "#f5edf0"))
        ir[mask >= .92, :3] = white
        # Keep the iris round. The lid deforms the visible opening, not the iris itself.
        opening = eye.copy()
        if "aperture" in e:
            aperture = polygon(e["aperture"], "eye opening")[y:y1, x:x1]
        else:
            aperture = np.zeros((h, w), np.uint8)
            aperture[j0-y:j1-y, i0-x:i1-x] = iris[:, :, 3]
            aperture = cv2.dilate(aperture, np.ones((1, max(3, w//3)), np.uint8))
        opening[:, :, 3] = np.minimum(opening[:, :, 3], aperture)
        iris_clip = opening[j0-y:j1-y, i0-x:i1-x, 3] > 128
        require(iris_clip[iris[:, :, 3] > 128].mean() >= .85, "The opening cuts off the visible iris. Check aperture.")
        pieces.extend([Piece("Rim"+side, group, x, y, eye, "open", side),
                       Piece("Open"+side, group, x, y, opening, "open", side),
                       Piece("Iris"+side, group, i0, j0, iris, "iris", side)])
        for smile, key in enumerate(("Blink", "Smile")):
            pieces.append(Piece(key+side, group, x, y, make_lid(w, h, ink, smile, side), key.lower(), side))
        if e.get("brow"):
            bb = box(e["brow"], "brow")
            pieces.append(Piece("Brow"+side, "Brows", *bb[:2], take(bb, "brow", e.get("browOutline")), "brow", side))

    x, y, x1, y1 = mouth
    lip = take(mouth, "mouth")
    pieces.append(Piece("Lips", "Mouth", x, y, lip, "lips"))
    mw = max(int((x1-x)*1.3), int(fw*.14), 14)
    mh = max(10, int(mw*.60))
    mx, my = (x+x1-mw)//2, (y+y1)//2 - int(mh*.32)
    require(0 <= mx and mx+mw <= W and 0 <= my and my+mh <= H, "Allow room below the lips.")
    pieces.append(Piece("Cavity", "Mouth", mx, my, oral_cavity(mw, mh), "cavity"))

    # Fill only areas occluded in the source. Restrict facial inpainting to the original alpha.
    radius = max(2, round(fw*.015))
    fill = cv2.inpaint(art[:, :, :3], occupied, radius, cv2.INPAINT_NS)
    if "skin" in plan:
        # Extend nearby skin tones without pulling dark eyeliner across the orbit.
        # A face polygon protects any fringe crossing the eye tips.
        base = color(plan["skin"])
        rgb = art[:, :, :3].astype(np.float32)
        samples = (np.max(abs(rgb-base), axis=2)<28) & (occupied==0)
        border = polygon(plan["face"], "face") if "face" in plan else None
    for (x, y, x1, y1), mask in patches:
        region = art[y:y1, x:x1, :3]
        tint = fill[y:y1, x:x1]
        if "skin" in plan:
            start, end = max(0,y-(y1-y)), min(H,y1+(y1-y))
            sample = samples[start:end, x:x1]
            tones = ((rgb[start:end, x:x1]*sample[:, :, None]).sum(axis=0) + base*4)/(sample.sum(axis=0)[:, None]+4)
            tint = np.broadcast_to(tones,region.shape)
            if border is not None:
                # Continue the material above and below the covered outer corner.
                hair = np.linspace(art[max(y-1,0),x:x1,:3],art[min(y1,H-1),x:x1,:3],y1-y)
                tint = np.where(border[y:y1,x:x1,None] > 128, tint, hair)
        region[:] = np.where((mask > .5)[:, :, None], tint, region)

    locks = plan.get("locks", [])
    require(isinstance(locks, list) and len(locks) <= 8, "Use at most eight hair/cloth polygons.")
    for i, poly in enumerate(locks):
        mask = polygon(poly, "lock")
        require(not np.any((occupied > 0) & (mask > 128)), "Lock overlaps another movable part.")
        occupied[mask > 128] = 255
        x, y, w, h = cv2.boundingRect(mask)
        patch = art[y:y+h, x:x+w].copy()
        patch[:, :, 3] = np.minimum(patch[:, :, 3], mask[y:y+h, x:x+w])
        require((patch[:, :, 3] > 0).sum() > 16, "Lock misses the artwork")
        pieces.append(Piece("Lock"+str(i+1), "Accessories", x, y, patch, "lock"))
        # A narrow underpaint protects the root when the tip swings away.
        inner = cv2.erode(mask, np.ones((3, 3), np.uint8))
        if inner.any():
            art[:, :, :3] = cv2.inpaint(art[:, :, :3], inner, max(2, radius//2), cv2.INPAINT_NS)

    # Split at the jaw with a small underlap. A shared lattice keeps both pieces registered.
    cut = min(H, b)
    foundation = []
    if cut < H-3 and art[cut:, :, 3].any():
        under = cut - max(2, min(10, fw//40))
        foundation.append(Piece("Body", "Body", 0, under, art[under:].copy()))
    else:
        cut = H
    foundation.append(Piece("Head", "Head", 0, 0, art[:cut].copy()))
    return name, head, slots, original, foundation + pieces
