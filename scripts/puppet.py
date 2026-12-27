"""Build a Cubism-oriented scene with dense key grids and editable source layers."""
from __future__ import annotations

import itertools
import json
import math

import numpy as np
from PIL import Image
from psd_tools import PSDImage

from artwork import read_art
from runtime import require


def grid(axes, evaluate):
    data = [{"id": "Param"+key, "keys": keys} for key, keys in axes]
    cells = []
    for rev in itertools.product(*(range(len(k)) for _, k in axes[::-1])):
        at = rev[::-1]
        values = [keys[i] for (_, keys), i in zip(axes, at)]
        cells.append({"at": list(at), **evaluate(*values)})
    return dict(axes=data, cells=cells)


def points(x, y):
    return np.stack([x, y], axis=-1).round(8).ravel().tolist()


def geometry(w, h, cols, rows):
    x, y = np.meshgrid(np.linspace(0, w, cols+1), np.linspace(0, h, rows+1))
    triangles = []
    for j in range(rows):
        for i in range(cols):
            a = j*(cols+1) + i
            b, c, d = a+1, a+cols+1, a+cols+2
            triangles.extend([a, b, d, a, d, c] if (i+j) % 2 == 0 else [a, b, c, b, d, c])
    return x, y, triangles


def smooth(x):
    t = np.clip(x, 0, 1)
    return t*t*(3-2*t)


def layout(pieces, size):
    """Pack cropped tiles with gutters. Trim free rectangles after each placement."""
    free = [(0, 0, size, size)]
    result = {}
    for p in sorted(pieces, key=lambda p: -p.pixels.size):
        h, w = p.pixels.shape[:2]
        w += 12
        h += 12
        candidates = [(min(r-x-w, b-y-h), y, x) for x, y, r, b in free if r-x >= w and b-y >= h]
        if not candidates:
            return None
        _, y, x = min(candidates)
        result[p.key] = (x+6, y+6)
        update = set()
        for a, t, r, b in free:
            if x >= r or y >= b or x+w <= a or y+h <= t:
                update.add((a, t, r, b))
                continue
            if a < x:
                update.add((a, t, x, b))
            if t < y:
                update.add((a, t, r, y))
            if x+w < r:
                update.add((x+w, t, r, b))
            if y+h < b:
                update.add((a, y+h, r, b))
        free = [(a,t,r,b) for a,t,r,b in update if not any(
            l <= a and u <= t and v >= r and z >= b and (a,t,r,b) != (l,u,v,z)
            for l,u,v,z in update)]
    return result


def performance(ir):
    ids = {p["id"] for p in ir["params"]}
    def expression(name, label, **params):
        values = [{"id": "Param"+key, "mode": "ADD", "v": v}
                  for key, v in params.items() if "Param"+key in ids]
        return dict(id=name, label=label, fadeIn=.24, fadeOut=.32, values=values)

    ir["expressions"] = [
        expression("neutral", "平靜", MouthForm=0, EyeBallForm=0),
        expression("smile", "微笑", MouthForm=.92, BrowLY=.20, BrowRY=.20, AngleZ=2),
        expression("gleeful", "欣喜", MouthForm=.62, MouthOpenY=.76, BrowLY=.48, BrowRY=.48,
                   EyeBallForm=.16, AngleZ=-5, AngleY=3),
        expression("smug", "得意", MouthForm=.84, MouthX=.92, BrowLY=.85, BrowRY=-.3,
                   EyeBallX=-.36, EyeBallY=-.2, AngleY=8, AngleZ=7),
        expression("tsundere", "別過視線", EyeBallX=-1, EyeBallY=.4, BrowAngle=.55, MouthForm=-.56,
                   MouthX=.58, MouthPucker=.36, AngleX=-17, AngleY=6, AngleZ=-5),
        expression("angry", "警戒", BrowLY=-.6, BrowRY=-.6, BrowAngle=1, MouthForm=-1,
                   EyeBallForm=-.44, AngleY=-5),
        expression("sulk", "不滿", MouthPucker=1, MouthForm=-.86, BrowAngle=.42, EyeBallY=.38,
                   AngleY=-6, AngleZ=6),
        expression("surprised", "訝異", MouthOpenY=.81, MouthPucker=.95, EyeBallForm=-1,
                   BrowLY=.88, BrowRY=.88, AngleY=4),
        expression("deadpan", "淡漠", BrowLY=-.42, BrowRY=-.42, MouthForm=.1, MouthPucker=.54,
                   EyeBallY=-.22, EyeBallForm=-.32),
        expression("shy", "害羞", EyeBallX=.68, EyeBallY=-.75, BrowAngle=-.56, MouthForm=.48,
                   AngleX=6, AngleY=-12, AngleZ=-8),
        expression("thinking", "思索", EyeBallX=-.54, EyeBallY=1, MouthPucker=.68, MouthX=.85,
                   BrowLY=.65, BrowRY=.28, AngleZ=10, AngleY=10),
        expression("curious", "好奇", BrowLY=.86, BrowRY=.16, EyeBallForm=.5, MouthForm=.42,
                   AngleZ=-16, AngleX=7),
        expression("excited", "雀躍", BrowLY=.76, BrowRY=.76, EyeBallForm=.85, MouthForm=1,
                   MouthOpenY=1, AngleZ=10, AngleY=5),
        expression("sad", "低落", BrowAngle=-1, MouthForm=-.88, EyeBallY=-.82,
                   AngleY=-13, AngleZ=-5),
        expression("awkward", "乾笑", MouthForm=.56, MouthX=-1, EyeBallX=.65,
                   BrowLY=.14, BrowRY=.72, BrowAngle=-.66, AngleX=-6, AngleZ=7),
        expression("nervous", "緊張", MouthForm=-.68, MouthOpenY=.36, EyeBallX=-.5,
                   EyeBallForm=-.82, BrowAngle=-.85, AngleY=-3),
    ]
    def clip(name, duration, **curves):
        return dict(id=name, group=name, duration=duration, loop=name=="Idle", fadeIn=.3, fadeOut=.35,
                    curves=[dict(id="Param"+k, frames=v) for k,v in curves.items()])
    ir["motions"] = [
        clip("Idle", 5, Breath=[[0,0],[1.3,.5],[2.45,1],[3.6,.48],[5,0]],
             AngleX=[[0,0],[1.5,-5],[3.4,4],[5,0]], BodyAngleX=[[0,0],[2,.9],[4,-.4],[5,0]]),
        clip("Nod", 2, AngleY=[[0,0],[.44,6],[.82,-19],[1.36,4],[2,0]],
             MouthForm=[[0,0],[.9,.9],[2,0]]),
        clip("Talk", 1.6, MouthOpenY=[[0,0],[.12,.56],[.25,.87],[.37,.09],[.50,.44],[.65,0],
             [.85,.84],[1.08,.34],[1.21,0],[1.38,.67],[1.6,0]], AngleZ=[[0,0],[.8,-5],[1.6,0]])
    ]
    ir["physics"] = [dict(id="PhysicsSetting1", name="Secondary motion",
        inputs=[dict(id="ParamAngleX", weight=100, source="X", reflect=False),
                dict(id="ParamAngleZ", weight=100, source="ANGLE", reflect=False)],
        outputs=[dict(id="ParamHairFront", vertex=1, scale=1.35, weight=100, source="ANGLE", reflect=False)],
        segments=[dict(length=14, mobility=.81, delay=.61, acceleration=1.38)])]


def build_scene(image, plan, build, source, qa):
    # Fit the complete scene into one editable atlas, including all alternate shapes.
    for limit in (1800, 1440, 1100, 800):
        name, head, _, original, pieces = read_art(image, plan, max_side=limit)
        for size in (512, 1024, 2048):
            positions = layout(pieces,size)
            if positions:
                break
        if positions:
            break
    require(positions, "Could not fit one atlas. Reduce the number or extent of hair and clothing sections.")
    H, W = original.shape[:2]
    l,t,r,b = head
    fw, fh, cx = r-l, b-t, (r+l)*.5
    params, warps, nodes = [], [], []
    groups = list(dict.fromkeys(p.group for p in pieces))
    ir = dict(name=name, width=W, height=H, nodes=nodes, params=params, warps=warps,
              parts=[dict(id="Part"+g,name=g) for g in groups],
              links=[["Param"+k, "Param"+v] for k,v in (("AngleX","AngleY"),("EyeBallX","EyeBallY"),
                    ("MouthForm","MouthOpenY"))],
              roles=[dict(id="LipSync",ids=["ParamMouthOpenY"])])
    signed = [-1,0,1]
    unit = [0,1]
    angles = [-30,0,30]
    keys, defaults = {}, {}
    def param(group, key, values=signed, default=0):
        keys[key], defaults[key] = values, default
        params.append({"id":"Param"+key,"group":group,"name":key,"min":values[0],"max":values[-1],"def":default})
    for k in ("AngleX", "AngleY", "AngleZ"):
        param("Head", k, angles)
    param("Body", "BodyAngleX", [-10,0,10])
    param("Body", "Breath", unit)
    param("Body", "HairFront")
    for side in ("L", "R"):
        if any(p.key=="Brow"+side for p in pieces):
            param("Brows", "Brow"+side+"Y")
    if any(p.kind == "brow" for p in pieces):
        param("Brows","BrowAngle")
    param("Eyes","EyeBallX")
    param("Eyes","EyeBallY")
    param("Eyes","EyeBallForm")
    param("Mouth","MouthX")
    param("Mouth","MouthPucker",unit)
    param("Mouth","MouthForm")
    param("Mouth","MouthOpenY",[0,.1,.5,1])
    bounds = {None:(0,0,1,1)}
    def local(parent, x, y):
        x0, y0, width, height = bounds[parent]
        return (x-x0)/width, (y-y0)/height

    def warp(label, part, parent, axes, fn, box=(0,0,W,H), divisions=(9,9)):
        x0,y0,x1,y1 = box
        bounds[label] = (x0,y0,x1-x0,y1-y0)
        cols,rows = divisions
        xx,yy,_ = geometry(x1-x0,y1-y0,cols,rows)
        def evaluate(*v):
            x,y = fn(xx+x0, yy+y0, *v)
            return dict(p=points(*local(parent, x, y)))
        warps.append(dict(id=label, name=label, part="Part"+part, parent=parent,
                          rows=rows, cols=cols, **grid([(k,keys[k]) for k in axes], evaluate)))

    def body(x,y,bend,breath):
        falloff = 1 - smooth((y-b)/max(H-b,fh*.55))
        shoulder = np.exp(-((y-b-.24*fh)/(.36*fh))**2)
        return (x + .024*fw*bend/10*falloff + .014*(x-cx)*shoulder*breath,
                y - .013*fh*breath*(.42*falloff + .58*shoulder))
    def tilt(x,y,z):
        k = (1 - smooth((y-b+.18*fh)/(.58*fh))) / np.maximum(1,abs(x-cx)/fw)
        a = -np.deg2rad(z*.33)*k
        return (cx + np.cos(a)*(x-cx)-np.sin(a)*(y-b), b + np.sin(a)*(x-cx)+np.cos(a)*(y-b))
    def turn(x,y,u,v):
        level = 1 - smooth((y-b+.15*fh)/(.40*fh))
        relief = np.exp(-((x-cx)/(.52*fw))**2-((y-b+.42*fh)/(.52*fh))**2)
        return (x + fw*u/30*level*(.025+.072*relief) - (x-cx)*abs(u/30)*.034*relief,
                y - fh*v/30*level*(.02+.036*relief) - (x-cx)*.014*u/30*relief)
    warp("BodyMotion", "Head", None, ["BodyAngleX","Breath"], body)
    warp("Tilt","Head","BodyMotion",["AngleZ"],tilt)
    warp("Perspective","Head","Tilt",["AngleX","AngleY"],turn)
    mouth = next(p for p in pieces if p.kind == "cavity")
    mh, mw = mouth.pixels.shape[:2]
    center = mouth.x + mw*.5
    def shape_mouth(x, y, offset, pucker):
        # Both the lip line and the open mouth share the same asymmetry and width.
        u = (x-center)/mw
        return (center + (x-center)*(1-.42*pucker) + .13*mw*offset,
                y - .15*mw*offset*u)
    warp("MouthShape","Mouth","Perspective",["MouthX","MouthPucker"],shape_mouth,
         (mouth.x-mw*.5,mouth.y-mh*.5,mouth.x+mw*1.5,mouth.y+mh*1.5),(3,3))

    def bind(p):
        parent = "MouthShape" if p.kind in ("lips","cavity") else "Perspective"
        h,w = p.pixels.shape[:2]
        cols,rows = max(6,math.ceil(w/48)),max(5,math.ceil(h/48))
        xx,yy,triangles = geometry(w,h,cols,rows)
        x,y = xx+p.x, yy+p.y
        px,py = local(parent,x,y)
        nx, ny = xx/w*2-1, yy/h
        axes = {"open":[],"iris":["EyeBallX","EyeBallY","EyeBallForm"],
                "lips":["MouthOpenY","MouthForm"],"cavity":["MouthOpenY","MouthForm"],
                "brow":["Brow"+p.side+"Y","BrowAngle"],"lock":["HairFront"],"fixed":["HairFront"]}[p.kind]
        def deform(*values):
            a = values[0] if values else 0.
            X,Y = x,y
            alpha = 1.
            if p.kind == "iris":
                X = x+.106*w*a + (xx-w*.5)*.14*values[2]
                Y = y-.065*h*values[1] + (yy-h*.5)*.14*values[2]
            elif p.kind == "brow":
                inner = -nx if p.side == "L" else nx
                Y = y - fh*.019*a + inner*w*.1*values[1]
            elif p.kind == "lips":
                alpha = 1-min(1.,a/.10)
                X = x + nx*.15*w*values[1]
                Y = y + (.34 - nx**2)*w*.19*values[1]
            elif p.kind == "cavity":
                alpha = min(1.,a/.10)
                X = x+nx*w*(.10*values[1]-.08*(1-a))
                Y = p.y + .32*h + (yy-.32*h)*(.045+.955*a) + (.19-nx**2)*w*.14*values[1]
            elif p.kind == "lock":
                X = x + min(.08*h,.28*w,fw*.055)*ny**1.8*a
                Y = y - .007*h*ny**2*abs(a)
            elif p.kind == "fixed":
                # Keep the eye region anchored. Only the outer silhouette lags.
                edge = smooth((abs(x-cx)/fw-.34)/.35)
                X = x + .035*fw*edge*smooth((y-t)/fh)*(1-smooth((y-b)/fh))*a
            qx,qy = local(parent,X,Y)
            return dict(d=points(qx-px,qy-py), opacity=alpha)
        form = grid([(key, keys[key]) for key in axes],deform)
        alpha = deform(*(defaults[k] for k in axes))["opacity"]
        return dict(id="ArtMesh"+p.key,name=p.key, part="Part"+p.group,parent=parent,
                    positions=points(px,py),triangles=triangles,x=p.x,y=p.y,w=w,h=h,order=100+len(nodes)*10,
                    alpha=alpha,fade=any(c["opacity"] != alpha for c in form["cells"]),
                    masks=["ArtMeshOpen"+p.side] if p.kind == "iris" else [], **form)

    build.mkdir()
    (build/"tiles").mkdir()
    psd = PSDImage.new("RGBA",(W,H),color=(0,0,0,0))
    folders = {g:psd.create_group(name=g) for g in groups}
    atlas = np.zeros((size,size,4),np.uint8)
    rest = Image.new("RGBA",(W,H))
    for p in pieces:
        m = bind(p)
        nodes.append(m)
        u,v = positions[p.key]
        w,h = m["w"],m["h"]
        atlas[v-2:v+h+2,u-2:u+w+2] = np.pad(p.pixels,((2,2),(2,2),(0,0)),mode="edge")
        uvx,uvy,_ = geometry(w,h,max(6,math.ceil(w/48)),max(5,math.ceil(h/48)))
        m.update(page=0, ax=u, ay=v, uv=points((uvx+u)/size,(uvy+v)/size))
        (build/"tiles"/(m["id"]+".rgba")).write_bytes(p.pixels.tobytes())
        tile = Image.fromarray(p.pixels)
        obj = folders[p.group].create_pixel_layer(tile,name=p.key,top=p.y,left=p.x)
        obj.visible = m["alpha"] > 0
        if obj.visible:
            rest.alpha_composite(tile,(p.x,p.y))
    source.mkdir()
    qa.mkdir()
    file = source/(name+".psd")
    psd.save(file)
    reopened = PSDImage.open(file)
    require([p.name for p in reopened.descendants() if not p.is_group()] ==
            [p.key for g in groups for p in pieces if p.group == g], "PSD layer readback mismatch")
    rest.save(qa/"neutral.png")
    before = original.astype(float)/255
    after = np.asarray(rest).astype(float)/255
    for pixels in (before,after):
        pixels[:,:,:3] *= pixels[:,:,3:4]
    error = np.max(abs(before-after),axis=-1)
    Image.fromarray((error*255).round().astype(np.uint8)).save(qa/"difference.png")
    require(error.mean() < .02, "Neutral reconstruction drifted. Check the landmarks.")
    Image.fromarray(atlas).save(build/"atlas.png")
    ir["pages"] = [dict(w=size,h=size,file="atlas.png")]
    performance(ir)
    (build/"rig.json").write_text(json.dumps(ir,ensure_ascii=False,allow_nan=False),encoding="utf-8")
    return ir, dict(canvas=[W,H],texture=size,psd_layers=len(pieces),parameters=len(params),
                    warps=len(warps),neutral_mae=round(float(error.mean()),6),
                    fraction_over_8=round(float((error>8/255).mean()),6))
