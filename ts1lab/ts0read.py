#!/usr/bin/env python3
"""層（SLYR）が複数あるファイル（.ts0 など）を読む: 層ごとの要素の一覧・縦書き・字ごとの文字サイズ・画像の部品

ts1core.TS1 は「層 1 つ・横書き・字の大きさは先頭の字」が前提なので、ここで足りない所を補う（.ts1 の打ち替えの道筋は変えない）。

分かったこと（2026-12-22 の .ts0 1 本。VWS の PNG は無いので、縦書きの位置は板との位置関係からの読み）:
  - .ts0 は .ts1 と同じ入れ物。SWRK の ESET の件数 = 層の数。並びは上の層から（最後が「基底レイヤ」）
  - 基底でない層には、名前のあとに OLO1（44 バイト）が入る
  - 縦書き: SCLS の 4 バイト目が 0x80。CSTR は (0, 0, 0, 行の長さ)。x = 字の中心線、y = 1 字目の上端
    字形は縦書き用の座標（上端から下向き。中心は 778 = (1802 − 246) / 2）で別に持ち、A・B・C は縦の送り
  - 画像 WPF0 の種類 19: 1 行ごとに Y・Cb・Cr・透明度 の順で入る。予測は同じ面の 1 行上（= 4 行前）
"""
import math
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import numpy as np  # noqa: E402

from ts1core import CELL, FIX, TS1, Scale, i32, read_str, u16, u32  # noqa: E402

V_CENTER = (1802 - 246) / 2          # 縦書きの字形の横の中心（2048 単位）


def split_layers(data):
    """→ [(層の名前, その層だけを持つ TS1 のバイト列)]（ファイルの並び = 上の層から）"""
    b = bytes(data)
    p, top, out = 0x10 + 18, None, []
    while p < len(b):
        if b[p:p + 4] == b"ESET":
            top = p
            p += 10
            continue
        s = u32(b, p + 4)
        if b[p:p + 4] == b"SLYR":
            sl = b[p:p + s]
            name, q = read_str(sl, 8)
            if sl[q + 2:q + 6] == b"OLO1":
                n = u32(sl, q + 6)
                sl = sl[:q + 2] + sl[q + 2 + n:]
                sl = sl[:4] + struct.pack("<I", len(sl)) + sl[8:]
            body = b[0x18:top] + b[top:top + 8] + struct.pack("<H", 1) + sl
            sw = b"SWRK" + struct.pack("<I", 8 + len(body)) + body
            x = b[8:0x10] + sw
            out.append((name, b"TSRC" + struct.pack("<I", 8 + len(x)) + x))
        p += s
    return out


class Text(TS1):
    """文字の要素 1 つ。縦書きと、字ごとの文字サイズ（ACSZ）を見る"""

    def vertical(self):
        b = self.data
        q = b.find(b"SCLS", self.off["CSML"], self.off["ESET_chars"])
        return q >= 0 and bool(b[q + 11] & 0x80)

    def line_len(self):
        """CSTR に入っている行の長さ px（横書き = 幅、縦書き = 高さ）"""
        q = self.off["CSTR"]
        return i32(self.data, q + (18 if self.vertical() else 14)) / FIX

    def char_sizes(self):
        cur, out = self.char_size, []
        for ch in self.chars:
            p = ch.attrs.get("ACSZ")
            if p is not None:
                cur = (i32(p, 2) / FIX, i32(p, 6) / FIX)
            out.append(cur)
        return out

    def upright(self, g):
        """縦書きの行の中で、横書きの字形のまま立っている字か（半角の数字など）"""
        return bool(g.contours) and g.bbox()[1] > 0

    def cells(self):
        """→ [{"ch", "g", "size", "mag", "gap", "adv"}]（終端を除く）と、行に掛かる倍率"""
        out = []
        for ch, sz, mg, sp in zip(self.chars, self.char_sizes(), self.magnifications(), self.spacings()):
            if ch.code in (0, 0x0A, 0x0D):
                continue
            g = self.glyph_at(ch.glyph_index)
            if self.vertical():
                px = sz[1] * mg[1] / 100
                adv = px if self.upright(g) else g.advance_fx(px) / FIX
            else:
                adv = g.advance_fx(sz[0] * mg[0] / 100) / FIX
            if ch.code == 0xE744:           # 幅 0 の印
                adv = 0.0
            out.append({"ch": ch, "g": g, "size": sz, "mag": mg, "gap": sp if out else 0.0, "adv": adv})
        f = 1.0
        if self.scls_mode() & 0x10:
            a, gp = sum(c["adv"] for c in out), sum(c["gap"] for c in out)
            if a + gp > self.line_len() + 1 / FIX and a > 0:
                f = (self.line_len() - gp) / a
        return out, f

    def natural_len(self):
        cs, f = self.cells()
        return sum(c["adv"] * f + c["gap"] for c in cs)

    def start(self):
        """行の始まり（横書き = x、縦書き = y）。幅に収める型で文言が短いときの揃えも見る"""
        s = self.pos[1] if self.vertical() else self.pos[0]
        if self.scls_mode() & 0x10 and (self.scls_mode() & 6) == 2:
            s += max(0.0, self.line_len() - self.natural_len()) / 2
        return s

    def layout_fx(self, newline_code=0x0D):
        cs, f = self.cells()
        out, p = [], self.start()
        for c in cs:
            p += c["gap"]
            (w, h), (mx, my), g = c["size"], c["mag"], c["g"]
            kx, ky = w * mx / 100 / CELL, h * my / 100 / CELL
            if self.vertical():
                if self.upright(g):
                    a, b_, c_ = struct.unpack_from("<iii", g.header_raw, 44)
                    x, y = self.pos[0] - (a + b_ + c_) / 2 * kx, p + 1802 * ky * f
                else:
                    x, y = self.pos[0] - V_CENTER * kx, p
                sc = Scale(kx, ky * f)
            else:
                x, y, sc = p, self.pos[1], Scale(kx * f, ky)
            out.append((c["ch"], g, int(math.floor(x * FIX)), y, sc))
            p += c["adv"] * f
        return out

    def visible_text(self):
        return "".join(ch.char for ch in self.chars if ch.code and not 0xE000 <= ch.code <= 0xF8FF)


def picture(raw):
    """画像のリソース（RPIC / RRAS）→ (名前, RGBA の配列)。種類 17 は濃さだけ（色は面の色で塗る）→ RGB は白"""
    import wpf
    x = wpf.Texture(raw)
    try:
        name, _ = read_str(raw, 8)
    except Exception:
        name = ""
    w, h = x.width, x.height
    if x.kind == 17:
        a = wpf.decode_plane(x.data, 0, w, h)[0]
        return name, np.dstack([np.full((h, w, 3), 255, np.uint8), a])
    if x.kind != 19:
        raise ValueError(f"知らない種類の画像です（{x.kind}）")
    rows = wpf.decode_plane(x.data, 0, w, h * 4)[0].astype(np.int64)
    d = rows.copy()
    d[1:] -= rows[:-1]
    d = np.cumsum((d % 256).reshape(h, 4, w), axis=0) % 256
    Y, cb, cr, a = (d[:, k].astype(float) for k in range(4))
    rgb = np.stack([Y + 1.5748 * (cr - 128), Y - 0.1873 * (cb - 128) - 0.4681 * (cr - 128), Y + 1.8556 * (cb - 128)], -1)
    return name, np.dstack([np.clip(np.floor(rgb + 0.5), 0, 255), a]).astype(np.uint8)


def read(data):
    """→ [{"name": 層の名前, "elements": [{"type": "text" / "figure", "index", ...}]}]（上の層から。要素は下から上の順）"""
    out = []
    for name, x in split_layers(data):
        t = TS1(x)
        figs = {f["index"]: f for f in t.figures()}
        els, k = [], 0
        for i, (tag, o, s) in enumerate(t.elements):
            if tag in ("CSML", "CSSL"):
                els.append({"type": "text", "index": i, "t": Text(x, k)})
                k += 1
                continue
            f = figs.get(i, {})
            m = x.find(b"MFIG", o, o + s)
            for kd in (b"MPIC", b"MRAS"):
                q = x.find(kd, o, o + s)
                if q > 0:               # .ts0 の画像は番号が u16（m + 10）。.ts1 の読み方（i32）でも同じ値になる
                    f = {**f, "kind": kd.decode(), "resource": u16(x, q + 10), "w": i32(x, q + 18) / FIX, "h": i32(x, q + 22) / FIX}
                    f["rect"] = (f["x"], f["y"] - f["h"], f["x"] + f["w"], f["y"])
                    f["pic_name"], f["pixels"] = picture(t.resources[f["resource"]][1])
            assert m > 0 or "pixels" in f, f"読めない図形です（要素 {i}）"
            els.append({"type": "figure", "index": i, "f": f})
        out.append({"name": name, "ts1": t, "elements": els})
    return out


def place_picture(px, rect, canvas=(1920, 1080), color=None):
    """画像を rect（実数の画素）に引き伸ばして置いた RGBA（canvas の大きさ）"""
    from PIL import Image
    W, H = canvas
    a = px.astype(np.float32)
    if color is not None:
        a[..., :3] = color
    a[..., :3] *= a[..., 3:] / 255
    h, w = a.shape[:2]
    l, t, r, b = rect
    n = 4                                 # 4 倍の細かさで置いてから平均する
    m = (w / ((r - l) * n), 0, -l * w / (r - l), 0, h / ((b - t) * n), -t * h / (b - t))
    x0, y0, x1, y1 = int(l) - 1, int(t) - 1, int(math.ceil(r)) + 1, int(math.ceil(b)) + 1
    m = (m[0], 0, (x0 - l) * w / (r - l), 0, m[4], (y0 - t) * h / (b - t))
    pad = np.pad(a, ((1, 1), (1, 1), (0, 0)))
    ch = [np.asarray(Image.fromarray(pad[..., k]).transform(((x1 - x0) * n, (y1 - y0) * n), Image.AFFINE,
                                                            (m[0], 0, m[2] + 1, 0, m[4], m[5] + 1), Image.BILINEAR))
          .reshape(y1 - y0, n, x1 - x0, n).mean((1, 3)) for k in range(4)]
    s = np.stack(ch, -1)
    s[..., :3] = np.where(s[..., 3:] > 0, s[..., :3] * 255 / np.maximum(s[..., 3:], 1e-6), 0)
    out = np.zeros((H, W, 4), np.uint8)
    out[y0:y1, x0:x1] = np.clip(np.floor(s + 0.5), 0, 255)
    return out


def render(layer, canvas=(1920, 1080), only=None):
    """層 1 つを VWS と同じ描き方で描く → RGBA（図形と影は近似）。only = 描く要素の番号の集合"""
    import vwslayers as L
    W, H = canvas
    rgb, A = np.zeros((H, W, 3), np.int64), np.zeros((H, W), np.int64)
    for e in layer["elements"]:
        if only is not None and e["index"] not in only:
            continue
        if e["type"] == "text":
            if not e["t"].visible_text():
                continue
            img = L._render_one(e["t"], canvas)[0]
        elif "pixels" in e["f"]:
            f = e["f"]
            c = f["decorations"][0]["color"][:3] if f["kind"] == "MRAS" else None
            img = place_picture(f["pixels"], f["rect"], canvas, c)
        else:
            img = L._render_figure(layer["ts1"], e["f"], canvas)[0]
        rgb, A = L.over(rgb, A, img[..., :3].astype(np.int64), img[..., 3].astype(np.int64))
    return np.dstack([np.clip(rgb, 0, 255), np.clip(A, 0, 255)]).astype(np.uint8)
