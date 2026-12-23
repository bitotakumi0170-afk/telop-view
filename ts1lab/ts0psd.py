#!/usr/bin/env python3
"""背景つきの名前板など（.ts0 / 図形つき .ts1）→ 文字だけ打ち替えられる PSD（Photoshop で組む）

  python ts0psd.py 入力.ts0 出力.psd [--run]
    … 出力.jsx（組み立てスクリプト）と 出力_部品\\*.png（画像の部品）、出力_見本.png（VWS と同じ描き方の絵）を作る。
      --run を付けると、起動している Photoshop（無ければ起動）で組んで PSD を保存する。ほかの書類には触らない

PSD の作り（VWS の層の決まりをそのまま写す）:
  - グループ = VWS の層（レイヤ #1 / 基底レイヤ）。中の並びは VWS の要素の並び（あとの要素が上）
  - 図形 1 つ = シェイプ 1 枚（ロックはかけない）。面 = 塗り、縁 = 境界線（外側）を VWS の縁の数だけ重ねる、影 = ドロップシャドウ
  - できた PSD からは、作業の跡（日時・Photoshop の履歴・書類の ID・レイヤーの更新時刻）を消す（scrub_psd / psd_traces）
  - 文字 = 打ち替えられるテキスト。文字の縁は境界線（外側）。中央の位置を保つので、文字数が変わっても板の真ん中に残る
"""
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import ts0read as T  # noqa: E402
from ts1core import CELL, glyph_abc  # noqa: E402

# VWS のフォント番号 → (Photoshop の PostScript 名, 縦位置のずれ（2048 単位）)。字形の枠・字幅が PC のフォントと一致したもの
FONTS = {1147: "SeuratProN-B", 1149: "SeuratProN-EB", 1119: "NewRodinPro-B", 1123: "NewRodinPro-UB"}
SUBSTITUTE = {"NewRodinProN-B": "NewRodinPro-B"}       # この PC に無い版 → 同じ書体の入っている版
SPACE = {"NewRodinPro-B": 345}                       # 半角スペースの幅（1/1000 em）。スーラ ProN は 325
Y_SHIFT = 183
KIND = {0: "面", 0x801: "面", 9: "縁", 1: "影", 16: "影", 3: "立体", 4: "縁（四角）", 0x800: "光彩"}


def hexc(c):
    return "#%02X%02X%02X" % tuple(c[:3])


def font_of(layer, t):
    if t.font_id in FONTS:
        return FONTS[t.font_id]
    e = t.font_name(t.font_id)
    if e:
        return SUBSTITUTE.get(e["postscript"], e["postscript"])
    raise ValueError(f"フォント番号 {t.font_id} が分かりません（ts0psd.FONTS に足してください）")


def shape_parts(f):
    """図形の装飾 → [シェイプの一覧]（上から）。装飾 1 層 = シェイプ 1 枚に分ける形（確かめ用。PSD には shape_one を使う）"""
    l, tp, r, b = f["rect"]
    grow, out, n_edge = 0.0, [], 0
    n_all = sum(1 for d in f["decorations"] if d["kind"] == 9)
    for d in f["decorations"]:
        k, w = d["kind"], d["width_px"]
        p = {"type": "shape", "color": list(d["color"][:3]), "opacity": round(d["opacity256"] / 256 * 100, 1), "feather": 0,
             "dx": 0, "dy": 0}
        if k == 9:
            grow += w
            n_edge += 1
            name = f"縁{n_edge if n_all > 1 else ''} {w}px {hexc(d['color'])}"
        elif k in (1, 16):
            p.update(dx=w, dy=d["width2_px"], feather=d["extra"])
            name = f"影 {w}px ぼかし{d['extra']} {p['opacity']:g}% {hexc(d['color'])}"
        elif k == 0:
            name = f"面 {hexc(d['color'])}"
        else:
            raise ValueError(f"図形の装飾 {KIND.get(k, k)} はまだシェイプにできません")
        rad = f.get("radius") or 0.0
        p.update(name=name, rect=[l - grow, tp - grow, r + grow, b + grow],
                 radius=round(min(rad, (r - l) / 2, (b - tp) / 2) + grow if rad else 0, 3))
        out.append(p)
    return out


def shape_one(f, name):
    """図形 1 つ → シェイプ 1 枚（ユーザーの指定 2026-12-22「レイヤーは増やさずに 1 枚で。エッジを増やして作る」）。
    面 = シェイプの塗り、縁 = レイヤースタイルの境界線（外側）を縁の数だけ重ねる、影 = ドロップシャドウ。
    VWS の縁は「その上の層を全部合わせた形」を広げるので、2 本目の境界線の太さは 1 本目との合計になる（下に敷かれて差の分だけ見える）。
    VWS の影も縁まで含めた形から落ちるが、Photoshop のドロップシャドウは塗りの形から落ちる →
    サイズ = 縁の合計 + ぼかし、スプレッド = 縁の合計 ÷ サイズ にして、縁の分だけ影を太らせる"""
    l, tp, r, b = f["rect"]
    rad = f.get("radius") or 0.0
    face = next((d for d in f["decorations"] if d["kind"] == 0), None)
    n = {"type": "shape", "name": name, "rect": [l, tp, r, b], "radius": round(min(rad, (r - l) / 2, (b - tp) / 2), 3),
         "color": list(face["color"][:3]) if face else [0, 0, 0], "opacity": 100.0,
         "fill": round(face["opacity256"] / 256 * 100, 1) if face else 0.0, "feather": 0, "dx": 0, "dy": 0,
         "strokes": [], "shadow": None}
    grow = 0
    for d in f["decorations"]:
        k, w = d["kind"], d["width_px"]
        if k == 0:
            continue
        if k == 9:
            grow += w
            n["strokes"].append({"size": grow, "color": list(d["color"][:3]), "opacity": round(d["opacity256"] / 256 * 100, 1)})
        elif k in (1, 16):
            dx, dy, blur = w, d["width2_px"], d["extra"]
            size = grow + blur
            n["shadow"] = {"dist": round(math.hypot(dx, dy), 4), "angle": round(math.degrees(math.atan2(dy, -dx)), 3),
                           "size": size, "choke": round(100 * grow / size, 2) if size else 0,
                           "color": list(d["color"][:3]), "opacity": round(d["opacity256"] / 256 * 100, 1)}
        else:
            raise ValueError(f"図形の装飾 {KIND.get(k, k)} はまだ 1 枚のシェイプにできません")
    return n


def text_base(t, name):
    """文字の装飾に「四角いベース」（種別 96）があれば、そのシェイプ 1 枚（無ければ None）。
    ベースの四角 = 字の並びの幅 × 字の形の高さ を、文字の縁の合計 + 種別 96 の太さ だけ広げたもの（実物 1 本の描画範囲 OFRI の左・上と合う。
    右・下は同じだけ広げたと仮定 = 未確認）。そのあとの四角い縁（種別 4）はベースの縁で、角が丸くならないよう
    「一番外の縁まで含めた四角」をシェイプにして、境界線を内側に重ねる"""
    import vwsrender
    deco = t.decorations()
    k = next((i for i, d in enumerate(deco) if d["kind"] == 96), None)
    if k is None:
        return None
    pad = sum(d["width_px"] for d in deco[:k] if d["kind"] in (9, 4)) + deco[k]["width_px"]
    L, T_, R, B = vwsrender.real_bbox(t)
    x0, x1 = t.start(), t.start() + t.natural_len()
    outer = sum(d["width_px"] for d in deco[k + 1:] if d["kind"] in (4, 9))
    rect = [x0 - pad - outer, T_ - pad - outer, x1 + pad + outer, B + pad + outer]
    strokes, g = [], 0
    for d in reversed(deco[k + 1:]):                       # 外側の縁から内側へ
        if d["kind"] in (4, 9) and d["width_px"] > 0:
            g += d["width_px"]
            strokes.append({"size": g, "color": list(d["color"][:3]), "opacity": round(d["opacity256"] / 256 * 100, 1), "inside": True})
    return {"type": "shape", "name": name, "rect": [round(v, 2) for v in rect], "radius": 0, "color": list(deco[k]["color"][:3]),
            "opacity": 100.0, "fill": round(deco[k]["opacity256"] / 256 * 100, 1), "feather": 0, "dx": 0, "dy": 0,
            "strokes": strokes, "shadow": None}


def s_color(t, part):
    return next(d for d in t.decorations_per_char()[part[0]] if d["kind"] == 0)["color"]


def text_spec(layer, t, name, part=None):
    """part = 書式のまとまり（t.chars の番号の並び）。渡すと、その字だけのテキストにする（位置は行の中のその字の所）"""
    cs, f = t.cells()
    v = t.vertical()
    while cs and not cs[-1]["g"].contours:         # 行末の空白・印は落とす（中央ぞろえがずれるため）
        cs.pop()
    # 目に見える行の長さと中央（VWS の x, y から）
    p = t.start()
    ends = []
    for c in cs:
        p += c["gap"]
        a = p
        p += c["adv"] * f
        ends.append((a, p))
    sel = [k for k, c in enumerate(cs) if part is None or any(c["ch"] is t.chars[i] for i in part)]
    mid = (ends[sel[0]][0] + ends[sel[-1]][1]) / 2
    txt, runs = "", []
    font = font_of(layer, t)
    sp_w = SPACE.get(font, 325)

    def bearing(c, side):
        """字の前（side 0）・後ろ（side 2）の余白 px（字形ヘッダの A・C。縦書きの字形は縦の値が入っている）"""
        a = glyph_abc(c["g"])
        return a[side] * c["size"][1] * c["mag"][1 if v else 0] / 100 / CELL * (f if True else 1)

    carry = 0.0                                   # 文字ツメで後ろの余白も減るぶん。次の字間に足して戻す
    tsume_next = 0.0
    for k, c in enumerate(cs):
        blank = c["ch"].code == 0xE73E              # VWS の 1/4 空白。フォントに U+2005 が無いので半角スペースにして幅をそろえる
        ch = " " if blank else c["ch"].char
        size = c["size"][1]
        nxt = (cs[k + 1]["gap"] if k + 1 < len(cs) else 0.0) + carry
        tsume, carry, tsume_next = tsume_next, 0.0, 0.0
        if tsume:
            nxt += tsume * bearing(c, 2)
        # 次の字で大きさが変わる所の詰め（「名前」と「（０年）」の間など）は、前の字のトラッキングに乗せると
        # 前の字を打ち替えたときに消える → 次の字の「文字ツメ」（字の前後の余白を割合で減らす）で持たせる
        if k + 1 < len(cs) and nxt < 0 and cs[k + 1]["size"] != c["size"] and cs[k + 1]["g"].contours \
                and not (v and t.upright(cs[k + 1]["g"])) and bearing(cs[k + 1], 0) >= -nxt:
            tsume_next = round(-nxt / bearing(cs[k + 1], 0), 4)
            nxt = 0.0
        track = int(round(nxt / size * 1000)) if k + 1 < len(cs) else 0
        if blank:
            track += 250 - sp_w
        run = {"size": size, "track": track, "h": round(c["mag"][0], 3), "v": round(c["mag"][1] * (f if v else 1), 3),
               "upright": bool(v and t.upright(c["g"])), "tsume": tsume}
        if not v:
            run["h"] = round(run["h"] * f, 3)
        if k in sel:
            if k == sel[-1]:
                run["track"] = (250 - sp_w) if blank else 0       # まとまりの最後の字（次の字は別のレイヤー）
            txt += ch
            runs.append(run)
    deco = t.decorations() if part is None else t.decorations_per_char()[part[0]]
    face = next(d for d in deco if d["kind"] == 0)
    edge = next((d for d in deco if d["kind"] == 9), None)
    # 縁が何本もある文字: 境界線（外側）を縁の数だけ重ねる。VWS の縁は上の層を合わせた形を広げるので、太さは足していく
    edges, grow = [], 0
    for d in deco:
        # 9 = 縁（丸く広げる）、4 = 四角い縁。96 = 文字の後ろに四角いベースを作る層（ユーザーの指摘 2026-12-24「実況の四角ベース」）で、
        # それより後ろの層はベースに掛かる → 文字の縁には入れない（ベースは text_base が別のシェイプにする）
        if d["kind"] == 96:
            break
        if d["kind"] in (9, 4) and d["width_px"] > 0:
            grow += d["width_px"]
            if edges and edges[-1]["color"] == list(d["color"][:3]):
                edges[-1]["size"] = grow
            else:
                edges.append({"size": grow, "color": list(d["color"][:3])})
    base = t.char_size[1]
    if v:
        anchor = [t.pos[0], mid]
    else:
        anchor = [mid, t.pos[1] - (Y_SHIFT + 0.26) * base / 2048]
    import vwsrender
    bb = vwsrender.real_bbox(t)                   # 字の形の範囲（縁は入れない）。打ち替えたあと、この長さに収める
    fit_len = (bb[3] - bb[1]) if v else (bb[2] - bb[0])
    if part is not None:
        fit_len = ends[sel[-1]][1] - ends[sel[0]][0] - bearing(cs[sel[0]], 0) - bearing(cs[sel[-1]], 2)
    return {"type": "text", "name": name, "text": txt, "font": font, "fit_len": round(fit_len, 2),
            "fit_base": runs[0]["v" if v else "h"], "size": cs[sel[0]]["size"][1], "vertical": v, "runs": runs, "anchor": anchor,
            "color": list(face["color"][:3]),
            "edge": {"size": edge["width_px"], "color": list(edge["color"][:3])} if edge else None, "edges": edges, "index": None}


def build(data, names=None, groups=None, hide=(), only=None, one=True, recolor=None, lock=False):
    """→ (組み立ての木, 層の一覧, 画像の部品 {ファイル名: 配列})。
    names = {(層, 要素): レイヤの名前}、groups = {層: [(名前, 最初の要素, 最後の要素), ...]}（続き番号の要素をまとめる）、only = 入れる層の番号、
    lock = 背景の図形をロックするか（既定はかけない。ユーザーの指定 2026-12-24「レイヤーロックはかけないで」）、
    recolor = 背景の図形の色替え {"#0E9806": "#1649E9"}（文字の色は変えない）、
    one = 図形 1 つを 1 枚のシェイプにする（縁 = 境界線の重ね、影 = ドロップシャドウ）。False なら装飾 1 層ごとに 1 枚"""
    layers = T.read(data)
    pics, tree = {}, []
    for n, l in reversed(list(enumerate(layers))):         # 下の層から
        if only is not None and n not in only:              # 使わない層（別のテロップの背景など）は入れない
            continue
        nodes = []
        for e in l["elements"]:
            nm = (names or {}).get((n, e["index"]))
            if e["type"] == "text":
                if not e["t"].visible_text():
                    continue
                # 字ごとに装飾（色・縁）が違う文字は、まとまりごとにテキストを分ける（Photoshop の境界線はレイヤー単位でしか付けられない）
                t = e["t"]
                per = [tuple((d["kind"], d["color_resource"], d["width_px"], d["opacity256"]) for d in ds) for ds in t.decorations_per_char()]
                parts = [r for r in t.style_runs(with_mag=False) if any(t.chars[i].code and not 0xE000 <= t.chars[i].code <= 0xF8FF and t.glyph_at(t.chars[i].glyph_index).contours for i in r)]
                base_nm = nm or "文字 " + t.visible_text()
                bs = text_base(t, base_nm.replace("文字 ", "図形 ", 1) + "のベース")
                if bs:                                      # 文字の後ろの四角いベース（VWS では文字の装飾の一部）→ シェイプ 1 枚を文字の下に
                    nodes.append({**bs, "index": e["index"], "lock": lock})
                if len({per[r[0]] for r in parts}) > 1:
                    for k, r in enumerate(parts):
                        s = text_spec(l, t, f"{base_nm} {k + 1}（{hexc(s_color(t, r))}）", part=r)
                        s["index"] = e["index"]
                        nodes.append(s)
                    continue
                s = text_spec(l, t, base_nm)
                s["index"] = e["index"]
            elif "pixels" in e["f"]:
                f = e["f"]
                pn = f["pic_name"].rstrip("#") or f"画像{e['index']}"
                fn = f"層{n}_要素{e['index']}.png"
                pics[fn] = T.place_picture(f["pixels"], f["rect"],
                                           color=f["decorations"][0]["color"][:3] if f["kind"] == "MRAS" else None)
                s = {"type": "png", "name": nm or pn, "png": fn, "index": e["index"], "lock": lock}
            else:
                if one:
                    s = {**shape_one(e["f"], nm or f"図形 {e['index']}"), "index": e["index"], "lock": lock}
                    for part in [s] + s["strokes"] + ([s["shadow"]] if s["shadow"] else []):
                        to = (recolor or {}).get(hexc(part["color"]))
                        if to:
                            part["color"] = [int(to[k:k + 2], 16) for k in (1, 3, 5)]
                else:
                    s = {"type": "group", "name": nm or f"図形 {e['index']}", "index": e["index"], "lock": lock,
                         "children": list(reversed(shape_parts(e["f"])))}
            nodes.append(s)
        gs = (groups or {}).get(n)
        if gs:
            packed = []
            for gname, a, b in gs:
                packed.append({"type": "group", "name": gname, "children": [s for s in nodes if a <= s["index"] <= b]})
            used = sum(len(g["children"]) for g in packed)
            assert used == len(nodes), "まとめに入っていない要素があります"
            nodes = packed
        tree.append({"type": "group", "name": l["name"], "children": nodes, "hidden": n in hide})
    return tree, layers, pics


JSX = r"""#target photoshop
var TREE = %(tree)s, PARTS = %(parts)s, OUT = %(out)s, PNG = %(png)s, ADJ = %(adj)s;
function c(x){return charIDToTypeID(x);} function s(x){return stringIDToTypeID(x);}
var NO = DialogModes.NO, LOG = [];
var oldD = app.displayDialogs; app.displayDialogs = DialogModes.NO;
var PROG = new File(PARTS + "/_進み具合.txt"); PROG.encoding = "UTF8"; PROG.open("w"); PROG.close();
function tsProg(x){ for (var i = 0; i < 40; i++) { if (PROG.open("a")) { var ok = PROG.writeln(x); PROG.close(); if (ok) return; } $.sleep(25); } }
var oldR = app.preferences.rulerUnits, oldT = app.preferences.typeUnits;
app.preferences.rulerUnits = Units.PIXELS; app.preferences.typeUnits = TypeUnits.PIXELS;
var doc = app.documents.add(1920, 1080, 72, "telop", NewDocumentMode.RGB, DocumentFill.TRANSPARENT);
var first = doc.activeLayer;
function tsTarget(){ var r = new ActionReference(); r.putEnumerated(c("Lyr "), c("Ordn"), c("Trgt")); return r; }
function tsRgb(a){ var k = new ActionDescriptor(); k.putDouble(c("Rd  "), a[0]); k.putDouble(c("Grn "), a[1]); k.putDouble(c("Bl  "), a[2]); return k; }
function tsShape(n, par){
  var tmp = par.artLayers.add(); doc.activeLayer = tmp;
  var d = new ActionDescriptor(), r = new ActionReference(); r.putClass(s("contentLayer")); d.putReference(c("null"), r);
  var u = new ActionDescriptor(), col = new ActionDescriptor(); col.putObject(c("Clr "), c("RGBC"), tsRgb(n.color));
  u.putObject(c("Type"), s("solidColorLayer"), col);
  var q = new ActionDescriptor(), P = c("#Pxl"); q.putInteger(s("unitValueQuadVersion"), 1);
  q.putUnitDouble(c("Top "), P, n.rect[1] + n.dy); q.putUnitDouble(c("Left"), P, n.rect[0] + n.dx);
  q.putUnitDouble(c("Btom"), P, n.rect[3] + n.dy); q.putUnitDouble(c("Rght"), P, n.rect[2] + n.dx);
  var cs = ["topRight", "topLeft", "bottomLeft", "bottomRight"];
  for (var i = 0; i < 4; i++) q.putUnitDouble(s(cs[i]), P, n.radius);
  u.putObject(c("Shp "), c("Rctn"), q);
  d.putObject(c("Usng"), s("contentLayer"), u); executeAction(c("Mk  "), d, NO);
  if (n.feather > 0) {                 // 作った直後（ベクトルマスクが選ばれている間）に設定する
    var e = new ActionDescriptor(); e.putReference(c("null"), tsTarget());
    var t = new ActionDescriptor(); t.putUnitDouble(s("vectorMaskFeather"), P, n.feather);
    e.putObject(c("T   "), c("Lyr "), t); executeAction(c("setd"), e, NO);
  }
  var L = doc.activeLayer; L.name = n.name; L.opacity = n.opacity;
  if (n.fill !== undefined && n.fill != 100) L.fillOpacity = n.fill;
  if ((n.strokes && n.strokes.length) || n.shadow) {          // 縁 = 境界線（外側）を重ねる。影 = ドロップシャドウ
    var e2 = new ActionDescriptor(), rf = new ActionReference(); rf.putProperty(c("Prpr"), c("Lefx")); rf.putEnumerated(c("Lyr "), c("Ordn"), c("Trgt"));
    e2.putReference(c("null"), rf); var fx = new ActionDescriptor(); fx.putUnitDouble(c("Scl "), c("#Prc"), 100);
    if (n.strokes && n.strokes.length) {
      var sl = new ActionList();
      for (var i = 0; i < n.strokes.length; i++) { var k = n.strokes[i], st = new ActionDescriptor();
        st.putBoolean(c("enab"), true); st.putBoolean(s("present"), true); st.putBoolean(s("showInDialog"), true);
        st.putEnumerated(c("Styl"), c("FStl"), c(k.inside ? "InsF" : "OutF")); st.putEnumerated(c("PntT"), c("FrFl"), c("SClr")); st.putEnumerated(c("Md  "), c("BlnM"), c("Nrml"));
        st.putUnitDouble(c("Opct"), c("#Prc"), k.opacity); st.putUnitDouble(c("Sz  "), P, k.size); st.putObject(c("Clr "), c("RGBC"), tsRgb(k.color));
        st.putBoolean(s("overprint"), false); sl.putObject(c("FrFX"), st); }
      fx.putList(s("frameFXMulti"), sl);
    }
    if (n.shadow) { var h = n.shadow, ds = new ActionDescriptor();
      ds.putBoolean(c("enab"), true); ds.putBoolean(s("present"), true); ds.putBoolean(s("showInDialog"), true); ds.putEnumerated(c("Md  "), c("BlnM"), c("Nrml"));
      ds.putObject(c("Clr "), c("RGBC"), tsRgb(h.color)); ds.putUnitDouble(c("Opct"), c("#Prc"), h.opacity); ds.putBoolean(c("uglg"), false);
      ds.putUnitDouble(c("lagl"), c("#Ang"), h.angle); ds.putUnitDouble(c("Dstn"), P, h.dist); ds.putUnitDouble(c("Ckmt"), P, h.choke); ds.putUnitDouble(c("blur"), P, h.size);
      ds.putUnitDouble(c("Nose"), c("#Prc"), 0); ds.putBoolean(c("AntA"), false); ds.putBoolean(s("layerConceals"), true);
      fx.putObject(c("DrSh"), c("DrSh"), ds); }
    e2.putObject(c("T   "), c("Lefx"), fx); executeAction(c("setd"), e2, NO);
  }
  return L;
}
function tsText(n, par){
  var L = par.artLayers.add(); doc.activeLayer = L; L.kind = LayerKind.TEXT; var ti = L.textItem;
  ti.contents = n.text;
  ti.font = n.font;
  ti.size = new UnitValue(n.size, "px");
  if (n.vertical) ti.direction = Direction.VERTICAL;
  ti.justification = Justification.CENTER; ti.autoKerning = AutoKernType.MANUAL; ti.antiAliasMethod = AntiAlias.STRONG;
  var k = new SolidColor(); k.rgb.red = n.color[0]; k.rgb.green = n.color[1]; k.rgb.blue = n.color[2]; ti.color = k;
  var td = executeActionGet(tsTarget()).getObjectValue(s("textKey"));
  var base = td.getList(s("textStyleRange")).getObjectValue(0).getObjectValue(s("textStyle")), list = new ActionList();
  for (var i = 0; i < n.runs.length; i++) {
    var q = n.runs[i], r = new ActionDescriptor(); r.putInteger(s("from"), i); r.putInteger(s("to"), i + 1);
    base.putUnitDouble(s("size"), c("#Pxl"), q.size); base.putUnitDouble(s("impliedFontSize"), c("#Pxl"), q.size); base.putInteger(s("tracking"), q.track);
    base.putDouble(s("mojiZume"), q.tsume || 0); base.putDouble(s("horizontalScale"), q.h); base.putDouble(s("verticalScale"), q.v);
    base.putEnumerated(s("autoKern"), s("autoKern"), s("manual")); base.putInteger(s("kerning"), 0);
    if (n.vertical) base.putEnumerated(s("baselineDirection"), s("baselineDirection"), s(q.upright ? "cross" : "withStream"));
    r.putObject(s("textStyle"), s("textStyle"), base); list.putObject(s("textStyleRange"), r);
  }
  td.putList(s("textStyleRange"), list);
  // 文字組み（約物半角）を切る: 既定のままだと行末の「）」が半分の幅に詰まり、中央ぞろえの行が 1/4 字ずれる
  var pl = td.getList(s("paragraphStyleRange")), pr = pl.getObjectValue(0), pp = pr.getObjectValue(s("paragraphStyle"));
  pp.putString(s("mojiKumiName"), "Photoshop6MojiKumiNone");
  var nl = new ActionList(), nr = new ActionDescriptor(); nr.putInteger(s("from"), 0); nr.putInteger(s("to"), n.text.length + 1);
  nr.putObject(s("paragraphStyle"), s("paragraphStyle"), pp); nl.putObject(s("paragraphStyleRange"), nr); td.putList(s("paragraphStyleRange"), nl);
  var d = new ActionDescriptor(); d.putReference(c("null"), tsTarget()); d.putObject(c("T   "), s("textLayer"), td); executeAction(c("setd"), d, NO);
  var a = ADJ[n.key] || [0, 0];
  ti.position = [new UnitValue(n.anchor[0] + a[0], "px"), new UnitValue(n.anchor[1] + a[1], "px")];
  L.name = n.name;
  if (n.edges && n.edges.length) {
    var e = new ActionDescriptor(), rf = new ActionReference(); rf.putProperty(c("Prpr"), c("Lefx")); rf.putEnumerated(c("Lyr "), c("Ordn"), c("Trgt"));
    e.putReference(c("null"), rf); var fx = new ActionDescriptor(); fx.putUnitDouble(c("Scl "), c("#Prc"), 100);
    var sl = new ActionList();
    for (var i = 0; i < n.edges.length; i++) { var st = new ActionDescriptor();
      st.putBoolean(c("enab"), true); st.putBoolean(s("present"), true); st.putBoolean(s("showInDialog"), true);
      st.putEnumerated(c("Styl"), c("FStl"), c("OutF")); st.putEnumerated(c("PntT"), c("FrFl"), c("SClr")); st.putEnumerated(c("Md  "), c("BlnM"), c("Nrml"));
      st.putUnitDouble(c("Opct"), c("#Prc"), 100); st.putUnitDouble(c("Sz  "), c("#Pxl"), n.edges[i].size);
      st.putObject(c("Clr "), c("RGBC"), tsRgb(n.edges[i].color)); st.putBoolean(s("overprint"), false); sl.putObject(c("FrFX"), st); }
    fx.putList(s("frameFXMulti"), sl);
    e.putObject(c("T   "), c("Lefx"), fx); executeAction(c("setd"), e, NO);
  }
  LOG.push(n.key + "\t" + ti.font + "\t" + ti.contents);
  return L;
}
function tsPng(n, par){
  var pd = app.open(new File(PARTS + "/" + n.png)), L = pd.activeLayer.duplicate(doc, ElementPlacement.PLACEATBEGINNING);
  pd.close(SaveOptions.DONOTSAVECHANGES); app.activeDocument = doc; L.name = n.name;
  var tmp = par.artLayers.add(); L.move(tmp, ElementPlacement.PLACEBEFORE); tmp.remove(); return L;
}
var LOCKS = [], HIDE = [];
function makeNode(n, par){
  tsProg(n.type + " " + n.name);
  if (n.type == "group") {
    var g = par.layerSets.add(); g.name = n.name;
    for (var i = 0; i < n.children.length; i++) makeNode(n.children[i], g);
    if (n.lock) LOCKS.push(g); if (n.hidden) HIDE.push(g); return g;
  }
  var L;                                                    // ExtendScript の ?: は左から結合するので、重ねて書かない
  if (n.type == "shape") L = tsShape(n, par); else if (n.type == "text") L = tsText(n, par); else L = tsPng(n, par);
  if (n.lock) LOCKS.push(L); return L;
}
try { for (var i = 0; i < TREE.length; i++) makeNode(TREE[i], doc); }
catch (err) { doc.close(SaveOptions.DONOTSAVECHANGES); app.preferences.rulerUnits = oldR; app.preferences.typeUnits = oldT; app.displayDialogs = oldD; tsProg("エラー: " + err + " (行 " + err.line + ")"); throw err; }
first.remove();
for (var i = 0; i < LOCKS.length; i++) LOCKS[i].allLocked = true;
function tsSavePng(f){ var o = new PNGSaveOptions(); doc.saveAs(new File(f), o, true, Extension.LOWERCASE); }
for (var i = 0; i < PNG.length; i++) {                       // 層ごとの絵（照合用）
  for (var j = 0; j < doc.layerSets.length; j++) doc.layerSets[j].visible = (doc.layerSets.length - 1 - j == i);
  tsSavePng(PNG[i]);
}
for (var j = 0; j < doc.layerSets.length; j++) doc.layerSets[j].visible = true;
for (var i = 0; i < HIDE.length; i++) HIDE[i].visible = false;
var o = new PhotoshopSaveOptions(); o.layers = true; o.embedColorProfile = true;
doc.saveAs(new File(OUT), o, true);
%(close)s
app.preferences.rulerUnits = oldR; app.preferences.typeUnits = oldT;
app.displayDialogs = oldD; tsProg("完了");
LOG.join("\n");
"""


FIT_JSX = r"""#target photoshop
// 文字を打ち替えたあとに実行する: 板からはみ出す文字を、型の文字と同じ長さに収まるように縮める（VWS の「幅に収める」と同じ考え方）。
// 短くした文字は元の太さに戻す。使い方: PSD を開いた状態で [ファイル] > [スクリプト] > [参照...] からこのファイルを選ぶ
var FIT = %(fit)s;
function c(x){return charIDToTypeID(x);} function s(x){return stringIDToTypeID(x);}
function tsFind(doc, path, name){ var g = doc; try { for (var i = 0; i < path.length; i++) g = g.layerSets.getByName(path[i]); return g.artLayers.getByName(name); } catch (e) { return null; } }
function tsRef(){ var r = new ActionReference(); r.putEnumerated(c("Lyr "), c("Ordn"), c("Trgt")); return r; }
function tsLen(vert){ var b = executeActionGet(tsRef()).getObjectValue(s("boundsNoEffects"));
  return vert ? b.getUnitDoubleValue(s("bottom")) - b.getUnitDoubleValue(s("top")) : b.getUnitDoubleValue(s("right")) - b.getUnitDoubleValue(s("left")); }
function tsScale(key, r){
  var td = executeActionGet(tsRef()).getObjectValue(s("textKey")), rs = td.getList(s("textStyleRange")), nl = new ActionList(), first = null;
  for (var i = 0; i < rs.count; i++) { var q = rs.getObjectValue(i), st = q.getObjectValue(s("textStyle"));
    var v = st.hasKey(s(key)) ? st.getDouble(s(key)) : 100; if (first === null) first = v;
    if (r != 1) { st.putDouble(s(key), Math.round(v * r * 100) / 100);
      var n = new ActionDescriptor(); n.putInteger(s("from"), q.getInteger(s("from"))); n.putInteger(s("to"), q.getInteger(s("to")));
      n.putObject(s("textStyle"), s("textStyle"), st); nl.putObject(s("textStyleRange"), n); } }
  if (r != 1) { td.putList(s("textStyleRange"), nl); var e = new ActionDescriptor(); e.putReference(c("null"), tsRef());
    e.putObject(c("T   "), s("textLayer"), td); executeAction(c("setd"), e, DialogModes.NO); }
  return first;
}
var tsMsg = [];
(function(){
  if (!app.documents.length) { tsMsg.push("PSD を開いてから実行してください"); return; }
  var doc = app.activeDocument, keep = doc.activeLayer, ou = app.preferences.rulerUnits; app.preferences.rulerUnits = Units.PIXELS;
  for (var i = 0; i < FIT.length; i++) {
    var f = FIT[i], L = tsFind(doc, f.path, f.name); if (!L || L.kind != LayerKind.TEXT) continue;
    doc.activeLayer = L; var key = f.vertical ? "verticalScale" : "horizontalScale", was = tsScale(key, 1) / f.base;
    for (var k = 0; k < 4; k++) {
      var cur = tsScale(key, 1) / f.base, w = tsLen(f.vertical), r = Math.min((f.len + 1) / w, 1 / cur);
      if (Math.abs(r - 1) < 0.003) break; tsScale(key, r);
    }
    var now = tsScale(key, 1) / f.base;
    if (Math.abs(now - was) > 0.004 || now < 0.996) tsMsg.push(f.path[f.path.length - 1] + " / " + f.name + "「" + L.textItem.contents + "」: " + Math.round(now * 100) + "%%");
  }
  try { doc.activeLayer = keep; } catch (e) {}
  app.preferences.rulerUnits = ou;
})();
var tsOut = tsMsg.length ? "枠に収めました（字の幅）:\n" + tsMsg.join("\n") : "はみ出している文字はありませんでした";
if (typeof TS_QUIET == "undefined") alert(tsOut);
tsOut;
"""


def fit_table(tree, path=()):
    out = []
    for n in tree:
        if n["type"] == "group":
            out += fit_table(n["children"], path + (n["name"],))
        elif n["type"] == "text":
            out.append({"path": list(path), "name": n["name"], "vertical": n["vertical"], "len": n["fit_len"], "base": n["fit_base"]})
    return out


def write_fit_jsx(tree, out_psd):
    """打ち替えたあとに実行する「枠に収める」スクリプトを PSD の隣に書く → そのパス"""
    p = os.path.splitext(os.path.abspath(out_psd))[0] + "_文字を枠に収める.jsx"
    with open(p, "w", encoding="utf-8-sig") as f:
        f.write(FIT_JSX % {"fit": json.dumps(fit_table(tree), ensure_ascii=False, indent=1)})
    return p


def keyed(tree, pre=""):
    for k, n in enumerate(tree):
        n["key"] = f"{pre}{k}"
        keyed(n.get("children", []), n["key"] + ".")
    return tree


def write_jsx(tree, pics, out_psd, adj=None, close=True):
    from PIL import Image
    stem = os.path.splitext(os.path.abspath(out_psd))[0]
    parts = stem + "_部品"
    os.makedirs(parts, exist_ok=True)
    for fn, a in pics.items():
        Image.fromarray(a, "RGBA").save(os.path.join(parts, fn))
    pngs = [os.path.join(parts, f"_照合{i}.png").replace("\\", "/") for i in range(len(tree))]
    j = lambda v: json.dumps(v, ensure_ascii=False)  # noqa: E731
    js = JSX % {"tree": json.dumps(keyed(tree), ensure_ascii=False, indent=1), "parts": j(parts.replace("\\", "/")),
                "out": j(os.path.abspath(out_psd).replace("\\", "/")), "png": j(pngs), "adj": j(adj or {}),
                "close": "doc.close(SaveOptions.DONOTSAVECHANGES);" if close else ""}
    p = os.path.join(parts, "_組み立て.jsx")
    with open(p, "w", encoding="utf-8-sig") as f:
        f.write(js)
    return p, pngs


# ---- PSD に残る作業の跡を消す（ユーザーの決まり: こちらの PC で作業した記録を、渡すファイルに残さない）
SCRUB_IDS = {1060: "XMP（作業した日時・Photoshop の版・書類の ID・保存の履歴）", 1058: "EXIF（Photoshop の版・保存した日時）",
             1061: "キャプションの控え", 1028: "IPTC（作者名などの欄）", 1054: "URL の一覧"}


def _psd_resources(b):
    """→ ([(番号, 中身の位置, 中身の長さ, 1 件の始まり, 1 件の終わり)], 区画の始まり, 区画の終わり)"""
    import struct
    p = 26
    p += 4 + struct.unpack_from(">I", b, p)[0]
    start = p + 4
    end = start + struct.unpack_from(">I", b, p)[0]
    q, out = start, []
    while q < end:
        rid = struct.unpack_from(">H", b, q + 4)[0]
        r = q + 6 + ((1 + b[q + 6] + 1) // 2) * 2
        sz = struct.unpack_from(">I", b, r)[0]
        nxt = r + 4 + sz + (sz & 1)
        out.append((rid, r + 4, sz, q, nxt))
        q = nxt
    return out, start, end


def psd_traces(path):
    """PSD の中に、作業の跡が残っていないか → [説明]（空なら無い）。
    見るもの: XMP・EXIF・IPTC、レイヤーごとの更新時刻、この PC のユーザー名・コンピュータ名、フォルダの場所、年月日の文字列"""
    import getpass
    import re
    import socket
    import struct
    b = open(path, "rb").read()
    rs, _s, _e = _psd_resources(b)
    out = [f"{SCRUB_IDS[rid]} が入っています" for rid, o, sz, q, n in rs if rid in SCRUB_IDS and sz > (4 if rid == 1054 else 0)]
    times = [struct.unpack_from(">d", b, m.end() + 4)[0] for m in re.finditer(b"layerTime", b) if b[m.end():m.end() + 4] == b"doub"]
    if any(times):
        out.append(f"レイヤーの更新時刻が {sum(1 for t in times if t)} か所に入っています")
    for label, w in (("ユーザー名", getpass.getuser()), ("コンピュータ名", socket.gethostname()), ("コンピュータ名", os.environ.get("COMPUTERNAME", ""))):
        for enc in ("utf-8", "utf-16-le", "utf-16-be"):
            if w and len(w) >= 3 and (w.encode(enc) in b or w.lower().encode(enc) in b.lower()):
                out.append(f"この PC の{label}が入っています")
                break
    if re.search(rb"[A-Za-z]:[\\/](?:Users|Program|Windows)", b) or re.search("\\\\Users\\\\".encode("utf-16-le"), b):
        out.append("フォルダの場所（パス）が入っています")
    if re.search(rb"20\d\d[-:]\d\d[-:]\d\d[T ]\d\d:\d\d", b):
        out.append("日時の文字列が入っています")
    return list(dict.fromkeys(out))


def scrub_psd(path):
    """PSD から作業の跡を消して上書きする → 消したものの一覧。絵・レイヤー・文字・効果には触らない。
      ・XMP / EXIF / IPTC などの付帯情報を外す（Photoshop は無くても開ける。次に保存した人の PC で新しく作られる）
      ・レイヤーごとの更新時刻（layerTime）を 0 にする
    残すもの: 「Adobe Photoshop 2027」という作ったソフトの名前（版の情報）、色のプロファイル、サムネイル。
    ファイルそのものの更新日時（エクスプローラに出る日時）は、ファイルの中身ではないので変えない"""
    import re
    import struct
    b = bytearray(open(path, "rb").read())
    done = []
    n = 0
    for m in re.finditer(b"layerTime", bytes(b)):
        if b[m.end():m.end() + 4] == b"doub" and struct.unpack_from(">d", b, m.end() + 4)[0]:
            struct.pack_into(">d", b, m.end() + 4, 0.0)
            n += 1
    if n:
        done.append(f"レイヤーの更新時刻 {n} か所")
    rs, start, end = _psd_resources(bytes(b))
    keep = bytearray()
    for rid, o, sz, q, nxt in rs:
        if rid in SCRUB_IDS and sz > (4 if rid == 1054 else 0):
            done.append(SCRUB_IDS[rid])
            continue
        keep += b[q:nxt]
    out = bytes(b[:start - 4]) + struct.pack(">I", len(keep)) + bytes(keep) + bytes(b[end:])
    if done:
        with open(path, "wb") as f:
            f.write(out)
    return done


class Watch:
    """Photoshop の見張り: 進み具合の記録を読み、処理の途中で出たダイアログの文面を控えて閉じる。止まったら知らせる"""

    def __init__(self, progress, stall=60, log=print):
        import threading
        self.progress, self.stall, self.log = progress, stall, log
        self.seen, self.stop, self.dialogs = set(self._dialogs()), threading.Event(), []
        self.th = threading.Thread(target=self._loop, daemon=True)

    @staticmethod
    def _dialogs():
        """→ {窓の番号: 文面}（Photoshop のダイアログ）"""
        import win32gui
        out = {}

        def f(h, _):
            if win32gui.IsWindowVisible(h) and win32gui.GetClassName(h) == "PSDialogBox":
                t = []
                try:
                    win32gui.EnumChildWindows(h, lambda c, _x: t.append(win32gui.GetWindowText(c)) or True, None)
                except Exception:
                    pass
                out[h] = " / ".join(x for x in t if x)
            return True
        win32gui.EnumWindows(f, None)
        return out

    def last(self):
        try:
            with open(self.progress, encoding="utf-8-sig") as f:
                return [x.strip() for x in f if x.strip()]
        except OSError:
            return []

    def _loop(self):
        import time

        import win32con
        import win32gui
        n, t0, told = 0, time.time(), False
        while not self.stop.wait(1.0):
            L = self.last()
            if len(L) != n:
                n, t0, told = len(L), time.time(), False
            for h, text in self._dialogs().items():
                if h in self.seen or not L:            # 前からある窓・自分の処理が始まる前の窓には触らない
                    continue
                self.seen.add(h)
                self.dialogs.append(text)
                self.log(f"  [見張り] ダイアログが出たので閉じます: {text}（{L[-1]} の所）")
                win32gui.PostMessage(h, win32con.WM_COMMAND, win32con.IDOK, 0)
                win32gui.EnumChildWindows(h, lambda c, _x: (win32gui.GetWindowText(c) == "OK"
                                                            and win32gui.PostMessage(c, win32con.BM_CLICK, 0, 0)) or True, None)
            if time.time() - t0 > self.stall and not told:
                told = True
                self.log(f"  [見張り] {self.stall} 秒進んでいません。最後: {L[-1] if L else '（まだ始まっていない）'}")

    def __enter__(self):
        self.th.start()
        return self

    def __exit__(self, *a):
        self.stop.set()
        self.th.join(3)


def run_photoshop(jsx, log=print):
    """組み立てスクリプトを Photoshop で動かす（見張りつき）→ スクリプトの返り値"""
    import win32com.client
    app = win32com.client.Dispatch("Photoshop.Application")
    with Watch(os.path.join(os.path.dirname(jsx), "_進み具合.txt"), log=lambda *x: log(*x, flush=True)) as w:
        try:
            return app.DoJavaScriptFile(jsx)
        except Exception as e:
            raise RuntimeError(f"Photoshop で止まりました。最後の記録: {w.last()[-2:]}  ダイアログ: {w.dialogs}") from e
