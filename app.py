import pdfplumber
import re
import json
import os
import shutil
import http.server
import threading
import time
import webview
import sys
import platform
import ctypes
import tempfile
import math
from collections import defaultdict
import google.generativeai as genai
import fitz
import base64
import urllib.request

try:
    from rapidocr_onnxruntime import RapidOCR
    OCR_AVAILABLE = True
except ImportError:
    OCR_AVAILABLE = False

if getattr(sys, 'frozen', False):
    application_path = sys._MEIPASS
else:
    application_path = os.path.dirname(os.path.abspath(__file__))

if platform.system() == "Windows":
    base_data_dir = os.path.join(os.environ.get('APPDATA', application_path), "DijitalOptikPro")
else:
    base_data_dir = os.path.join(os.path.expanduser("~"), ".dijital_optik_pro")

os.makedirs(base_data_dir, exist_ok=True)

def get_gemini_key():
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if key:
        return key
    secret_path = os.path.join(base_data_dir, "gemini_key.txt")
    if os.path.exists(secret_path):
        try:
            with open(secret_path, "r", encoding="utf-8") as f:
                k = f.read().strip()
                if k:
                    return k
        except Exception:
            pass
    return None

LIB_DIR = os.path.join(base_data_dir, "kayitli_testler")
ANS_DIR = os.path.join(base_data_dir, "cevaplar")
CURRENT_PDF_PATH = os.path.join(base_data_dir, "current.pdf")
os.makedirs(LIB_DIR, exist_ok=True)
os.makedirs(ANS_DIR, exist_ok=True)

current_port = None
OCR_DPI = 300

OCR_DEBUG = []
OCR_DEBUG_ACTIVE = [False]
OCR_DEBUG_LAST = [0.0]

def dbg(line=""):
    if OCR_DEBUG_ACTIVE[0]:
        OCR_DEBUG.append(str(line))

def dbg_flush():
    try:
        with open(os.path.join(base_data_dir, "ocr_debug.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(OCR_DEBUG))
    except Exception:
        pass

def sanitize_filename(name):
    name = os.path.basename(name)
    name = name.replace('\\', '').replace('/', '')
    return re.sub(r'[^\w\-_\. ]', '_', name)

CHOICE_CHAR_MAP = {
    'A': 'A', 'B': 'B', 'C': 'C', 'D': 'D', 'E': 'E',
    'Ç': 'C', 'G': 'C',
    'O': 'C', 'Q': 'C',
    '(': 'C', '‹': 'C', '[': 'C'
}
PUNCT = ').:）．：'

def merge_split_tokens(tokens):
    punct = [t for t in tokens if t['text'].strip() and t['text'].strip()[0] in PUNCT]
    used, out = set(), []
    for t in tokens:
        txt = t['text'].strip()
        if len(txt) == 1 and txt[0] in CHOICE_CHAR_MAP:
            best = None
            for p in punct:
                if id(p) in used:
                    continue
                if abs(p['top'] - t['top']) < 5 and -2 <= (p['x0'] - t['x1']) < 6:
                    best = p
                    break
            if best:
                used.add(id(best))
                nt = dict(t)
                nt['text'] = txt + best['text'].strip()
                nt['x1'] = max(t['x1'], best['x1'])
                out.append(nt)
                continue
        out.append(t)
    return out

def watermark_columns(tokens):
    singles = []
    for t in tokens:
        txt = t['text'].strip()
        if len(txt) == 1 and txt.isalpha():
            singles.append((float(t['x0']), txt.upper()))
    singles.sort(key=lambda s: s[0])
    clusters = []
    for x, ch in singles:
        if clusters and x - clusters[-1][1] <= 6:
            clusters[-1][1] = x
            clusters[-1][2].append(ch)
        else:
            clusters.append([x, x, [ch]])
    bad = []
    for lo, hi, chars in clusters:
        if len(chars) >= 3 and (any(c not in 'ABCDE' for c in chars) or len(set(chars)) < len(chars)):
            dbg(f"  LOGO SÜTUNU TESPİT: x {lo:.0f}-{hi:.0f} harfler={''.join(chars)}")
            bad.append((lo, hi))
    return bad

def in_logo(x, bad):
    return any(lo - 2 <= x <= hi + 2 for lo, hi in bad)

def build_options(tokens, keep_candidates=False):
    tokens = merge_split_tokens(tokens)
    bad = watermark_columns(tokens)
    options, candidates = [], []
    for t in tokens:
        txt = t['text'].strip()
        if not txt:
            continue
        first = CHOICE_CHAR_MAP.get(txt[0])
        w = t['x1'] - t['x0']
        h = t['bottom'] - t['top']
        small = (w <= 30 and h <= 20)
        score = t.get('score', 1.0)
        if not first:
            if keep_candidates and small and score < 0.5:
                candidates.append({"x": t['x0'], "y": t['top'], "w": w, "h": h, "used": False})
            continue
        ch = None
        bare = False
        if len(txt) == 1:
            if txt[0] != '0':
                if in_logo(t['x0'], bad):
                    dbg(f"  RED (logo): '{txt}'")
                else:
                    ch = first
                    bare = True
        elif txt[1] in PUNCT or txt[1].isspace():
            if txt[0] != '0' or txt[1] in PUNCT:
                ch = first
        if ch:
            box_w = min(float(w), 18.0) if w > 0 else 14.0
            box_h = min(float(h), 15.0) if h > 0 else 12.0
            options.append({"char": ch, "x": float(t['x0']), "y": float(t['top']),
                            "w": box_w, "h": box_h, "bare": bare})
        else:
            if keep_candidates and small:
                candidates.append({"x": t['x0'], "y": t['top'], "w": w, "h": h, "used": False})
    return options, candidates

def cluster_rows(opts, tol=6):
    by_y = sorted(opts, key=lambda o: o['y'])
    rows = []
    for o in by_y:
        if rows and abs(rows[-1][0]['y'] - o['y']) < tol:
            rows[-1].append(o)
        else:
            rows.append([o])
    return rows

def reading_order(opts):
    out = []
    for r in cluster_rows(opts, tol=6):
        out.extend(sorted(r, key=lambda o: o['x']))
    return out


def is_answer_key_page(tokens, options):
    if not tokens:
        return False
    # 1) Üst başlıkta CEVAP ANAHTARI / CEVAPLAR / ÇÖZÜM / ÇÖZÜMLER kontrolü
    top_texts = [t['text'].strip().upper() for t in tokens if float(t.get('top', 999)) < 160]
    joined_top = " ".join(top_texts)
    if any(kw in joined_top for kw in ("CEVAP ANAHTARI", "CEVAPLAR", "ÇÖZÜMLER", "ÇÖZÜM", "YANIT ANAHTARI")):
        return True

    # 1b) Çözüm sayfalarında yer alan "CEVAP:" / "CEVAP A" blokları kontrolü
    full_upper = " ".join(t['text'].strip().upper() for t in tokens)
    cevap_hits = len(re.findall(r'\bCEVAP\s*[:\-]?\s*[A-E]\b', full_upper))
    if cevap_hits >= 2:
        return True

    # 2) Yoğun "1-A", "2.B", "15: C" kalıbı kontrolü
    pair_hits = 0
    for t in tokens:
        txt = t['text'].strip()
        if re.match(r'^\d{1,3}\s*[-.:)]\s*[A-Ea-e]$', txt):
            pair_hits += 1
    if pair_hits >= 6:
        return True

    # 3) Noktalamasız çıplak A-E harfi yoğunluğu (cevap tabloları)
    bare_count = sum(1 for o in options if o.get('bare'))
    punct_count = sum(1 for o in options if not o.get('bare'))
    if bare_count >= 10 and bare_count > punct_count * 2:
        return True
    if len(options) > 0 and bare_count == len(options) and bare_count >= 5:
        return True

    return False

def compute_split_x(options, page_width, tokens=None, vertical_lines=None):
    pw = float(page_width)
    lo_bound = pw * 0.44
    hi_bound = pw * 0.58
    fallback = pw / 2.0

    # 1) Sayfa ortasinda boydan boya dikey cizgi varsa doğrudan onu kullan
    if vertical_lines:
        mid_lines = [x for x in vertical_lines if lo_bound <= x <= hi_bound]
        if mid_lines:
            return sum(mid_lines) / len(mid_lines)

    # 2) Sayfadaki tum kelimelerin (metin bloklarinin) X dagiliminda en bos dikey koridoru bul
    if tokens and len(tokens) >= 15:
        step = 4
        best_x = None
        min_hits = float('inf')
        best_center_dist = float('inf')
        x_scan = int(lo_bound)
        x_end = int(hi_bound)
        while x_scan <= x_end:
            hits = 0
            for t in tokens:
                tx0 = float(t.get('x0', 0))
                tx1 = float(t.get('x1', tx0))
                # Sayfa genisliginin %45'inden uzun baslik/altbilgi satirlarini yoksay
                if (tx1 - tx0) > pw * 0.45:
                    continue
                if (tx0 - 2) <= x_scan <= (tx1 + 2):
                    hits += 1
            dist_mid = abs(x_scan - fallback)
            if hits < min_hits or (hits == min_hits and dist_mid < best_center_dist):
                min_hits = hits
                best_center_dist = dist_mid
                best_x = float(x_scan)
            x_scan += step
        if best_x is not None and min_hits <= 2:
            return best_x

    # 3) Yedek (Fallback): Siklarin X koordinatlarindaki en genis bosluk (0.35-0.65 bandinda)
    rows = cluster_rows(options, tol=6)
    vertical_opts = []
    for r in rows:
        rs = sorted(r, key=lambda o: o['x'])
        is_horizontal_row = len(rs) >= 3 and (rs[-1]['x'] - rs[0]['x']) > 110
        if not is_horizontal_row:
            vertical_opts.extend(rs)
    pool = vertical_opts if len(vertical_opts) >= 4 else options

    a_opts = sorted([o for o in pool if o['char'] == 'A'], key=lambda o: o['x'])
    if len(a_opts) >= 2:
        xs = [round(a['x']) for a in a_opts]
        best, ai = 0, -1
        for i in range(len(xs) - 1):
            gap = xs[i + 1] - xs[i]
            mid = (xs[i] + xs[i + 1]) / 2.0
            if gap > best and lo_bound <= mid <= hi_bound:
                best, ai = gap, i
        if ai != -1 and best >= pw * 0.2:
            lo, hi = xs[ai], xs[ai + 1]
            allx = sorted(set(round(o['x']) for o in pool if lo < o['x'] < hi))
            bounds = [lo] + allx + [hi]
            bgap, bmid = 0, (lo + hi) / 2.0
            for i in range(len(bounds) - 1):
                g = bounds[i + 1] - bounds[i]
                cand_mid = (bounds[i] + bounds[i + 1]) / 2.0
                if g > bgap and lo_bound <= cand_mid <= hi_bound:
                    bgap, bmid = g, cand_mid
            return bmid

    xs_all = sorted(set(round(o['x']) for o in pool))
    if len(xs_all) >= 2:
        bgap, bmid = 0, fallback
        for i in range(len(xs_all) - 1):
            g = xs_all[i + 1] - xs_all[i]
            cand_mid = (xs_all[i] + xs_all[i + 1]) / 2.0
            if g > bgap and lo_bound <= cand_mid <= hi_bound:
                bgap, bmid = g, cand_mid
        if bgap >= pw * 0.12:
            return bmid
    return fallback

def synthesize_missing_all(g):
    existing_chars = set(o['char'] for o in g)
    missing = [c for c in 'ABCDE' if c not in existing_chars]
    if not missing or len(g) < 2:
        return []

    by_char = {o['char']: o for o in g}
    xs = [o['x'] for o in g]
    ys = [o['y'] for o in g]
    created = []

    # 1) Dikey tek sutun duzeni: x farki kucukse
    if max(xs) - min(xs) <= 14:
        x_mean = sum(xs) / len(xs)
        ordered_y = sorted(
            [(o['y'], o['char']) for o in g], key=lambda item: item[0]
        )
        # Eger sadece 2 sik varsa (ornegin A ve altta B olarak okunan ama aslinda E olan sik) ve aradaki fark 52-85 birimse:
        if len(g) == 2 and 'A' in by_char and 'E' not in by_char:
            y_top = ordered_y[0][0]
            y_bot = ordered_y[1][0]
            span = y_bot - y_top
            if 52.0 <= span <= 85.0:
                other_o = [o for o in g if o['char'] != 'A'][0]
                other_o['char'] = 'E'
                by_char = {o['char']: o for o in g}
                dy = span / 4.0
                for idx_m, m in enumerate(['B', 'C', 'D'], start=1):
                    new_o = {
                        'char': m,
                        'x': x_mean,
                        'y': y_top + dy * idx_m,
                        'w': 14.0,
                        'h': 12.0,
                        'estimated': True,
                    }
                    by_char[m] = new_o
                    created.append(new_o)
                return created

        diffs = [
            ordered_y[i + 1][0] - ordered_y[i][0]
            for i in range(len(ordered_y) - 1)
            if 4 < (ordered_y[i + 1][0] - ordered_y[i][0]) <= 38
        ]
        dy = sorted(diffs)[len(diffs) // 2] if diffs else 16.5

        for m in missing:
            idx_m = 'ABCDE'.index(m)
            ref_y = None
            for prev_i in range(idx_m - 1, -1, -1):
                prev_c = 'ABCDE'[prev_i]
                if prev_c in by_char:
                    ref_y = by_char[prev_c]['y'] + dy * (idx_m - prev_i)
                    break
            if ref_y is None:
                for next_i in range(idx_m + 1, 5):
                    next_c = 'ABCDE'[next_i]
                    if next_c in by_char:
                        ref_y = by_char[next_c]['y'] - dy * (next_i - idx_m)
                        break
            if ref_y is None:
                ref_y = max(ys) + dy
            new_o = {
                'char': m,
                'x': x_mean,
                'y': ref_y,
                'w': 12,
                'h': 12,
                'estimated': True,
            }
            by_char[m] = new_o
            created.append(new_o)
        return created

    # 2a) Tek satir yatay duzen: tum mevcut siklar ayni yatay satirdaysa (y farki <= 8) ve D varsa
    if max(ys) - min(ys) <= 8 and 'D' in by_char:
        ordered_x = sorted(g, key=lambda o: o['x'])
        x_diffs = [
            ordered_x[i + 1]['x'] - ordered_x[i]['x']
            for i in range(len(ordered_x) - 1)
            if ordered_x[i + 1]['x'] - ordered_x[i]['x'] > 15
        ]
        dx_line = sorted(x_diffs)[len(x_diffs) // 2] if x_diffs else 45.0
        y_line = sum(ys) / len(ys)
        for m in missing:
            idx_m = 'ABCDE'.index(m)
            ref_x = None
            for prev_i in range(idx_m - 1, -1, -1):
                prev_c = 'ABCDE'[prev_i]
                if prev_c in by_char:
                    ref_x = by_char[prev_c]['x'] + dx_line * (idx_m - prev_i)
                    break
            if ref_x is None:
                for next_i in range(idx_m + 1, 5):
                    next_c = 'ABCDE'[next_i]
                    if next_c in by_char:
                        ref_x = by_char[next_c]['x'] - dx_line * (next_i - idx_m)
                        break
            if ref_x is not None:
                new_o = {
                    'char': m,
                    'x': ref_x,
                    'y': y_line,
                    'w': 12,
                    'h': 12,
                    'estimated': True,
                }
                by_char[m] = new_o
                created.append(new_o)
        return created

    # 2b) Yatay / Ustte 3 (A, B, C) - Altta 2 (D, E) duzeni
    top_row = sorted(
        [o for o in g if o['char'] in ('A', 'B', 'C')], key=lambda o: o['x']
    )
    bot_row = sorted(
        [o for o in g if o['char'] in ('D', 'E')], key=lambda o: o['x']
    )

    dx_vals = []
    if len(top_row) >= 2:
        dx_vals.extend(
            top_row[i + 1]['x'] - top_row[i]['x']
            for i in range(len(top_row) - 1)
            if top_row[i + 1]['x'] - top_row[i]['x'] > 15
        )
    if len(bot_row) >= 2:
        dx_vals.extend(
            bot_row[i + 1]['x'] - bot_row[i]['x']
            for i in range(len(bot_row) - 1)
            if bot_row[i + 1]['x'] - bot_row[i]['x'] > 15
        )
    dx = sorted(dx_vals)[len(dx_vals) // 2] if dx_vals else 85.0

    if top_row and bot_row:
        dy_vals = [
            b['y'] - t['y']
            for t in top_row
            for b in bot_row
            if (b['y'] - t['y']) > 5
        ]
        dy = sorted(dy_vals)[len(dy_vals) // 2] if dy_vals else 16.5
    else:
        dy = 16.5

    for c_top in ('A', 'B', 'C'):
        if c_top not in by_char:
            if c_top == 'B' and 'A' in by_char and 'C' in by_char:
                nx = (by_char['A']['x'] + by_char['C']['x']) / 2
                ny = (by_char['A']['y'] + by_char['C']['y']) / 2
            elif c_top == 'B' and 'A' in by_char:
                nx = by_char['A']['x'] + dx
                ny = by_char['A']['y']
            elif c_top == 'C' and 'B' in by_char:
                nx = by_char['B']['x'] + dx
                ny = by_char['B']['y']
            elif c_top == 'A' and 'B' in by_char:
                nx = by_char['B']['x'] - dx
                ny = by_char['B']['y']
            else:
                continue
            new_o = {
                'char': c_top,
                'x': nx,
                'y': ny,
                'w': 12,
                'h': 12,
                'estimated': True,
            }
            by_char[c_top] = new_o
            created.append(new_o)

    # D -> A ve B'nin orta alt noktasi
    if 'D' not in by_char:
        if 'A' in by_char and 'B' in by_char:
            dx_pos = (by_char['A']['x'] + by_char['B']['x']) / 2
            dy_pos = max(by_char['A']['y'], by_char['B']['y']) + dy
        elif 'E' in by_char:
            dx_pos = by_char['E']['x'] - dx
            dy_pos = by_char['E']['y']
        elif 'A' in by_char:
            dx_pos = by_char['A']['x'] + dx * 0.5
            dy_pos = by_char['A']['y'] + dy
        else:
            dx_pos = min(xs) + dx * 0.5
            dy_pos = max(ys) + dy
        new_d = {
            'char': 'D',
            'x': dx_pos,
            'y': dy_pos,
            'w': 12,
            'h': 12,
            'estimated': True,
        }
        by_char['D'] = new_d
        created.append(new_d)

    # E -> B ve C'nin orta alt noktasi
    if 'E' not in by_char:
        if 'B' in by_char and 'C' in by_char:
            ex_pos = (by_char['B']['x'] + by_char['C']['x']) / 2
            ey_pos = max(by_char['B']['y'], by_char['C']['y']) + dy
        elif 'D' in by_char:
            ex_pos = by_char['D']['x'] + dx
            ey_pos = by_char['D']['y']
        elif 'B' in by_char:
            ex_pos = by_char['B']['x'] + dx * 0.5
            ey_pos = by_char['B']['y'] + dy
        else:
            ex_pos = max(xs)
            ey_pos = max(ys) + dy
        new_e = {
            'char': 'E',
            'x': ex_pos,
            'y': ey_pos,
            'w': 12,
            'h': 12,
            'estimated': True,
        }
        by_char['E'] = new_e
        created.append(new_e)

    return created

def synthesize_missing(g):
    created = synthesize_missing_all(g)
    return created[0] if created else None

def group_options_into_questions(options, page_width, extra_candidates=None, tokens=None, vertical_lines=None):
    if not options:
        return []

    # 1) Her sayfa icin dinamik sutun cizgisini (split_x) ONCE hesapla
    split_x = compute_split_x(options, page_width, tokens=tokens, vertical_lines=vertical_lines)

    # 2) Siklari once sol ve sag sutuna ayir (sutunlar arasi yatay birlesmeyi kesin olarak onler)
    left_all = [o for o in options if o['x'] < split_x]
    right_all = [o for o in options if o['x'] >= split_x]

    # Sol sutunda tek satir yatay (A, B, C) varsa ve ayni y hizasinda D/E sag sutunun A hizasinin solunda kalmissa sola geri al
    right_a_xs = [o['x'] for o in right_all if o['char'] == 'A']
    right_col_anchor = min(right_a_xs) if right_a_xs else (split_x + 25.0)
    left_rows = cluster_rows(left_all, tol=6)
    for lr in left_rows:
        lrs = sorted(lr, key=lambda o: o['x'])
        if len(lrs) >= 3 and [o['char'] for o in lrs[:3]] == ['A', 'B', 'C']:
            row_y = sum(o['y'] for o in lrs) / len(lrs)
            moved = []
            for ro in right_all:
                if ro['char'] in ('D', 'E') and abs(ro['y'] - row_y) <= 6 and ro['x'] < (right_col_anchor - 12.0):
                    moved.append(ro)
            if moved:
                for m in moved:
                    right_all.remove(m)
                    left_all.append(m)

    def process_side(side_opts, side_is_left):
        if not side_opts:
            return []

        rows = cluster_rows(side_opts, tol=6)
        horizontal_groups = []
        remaining_options = []

        for r in rows:
            rs = sorted(r, key=lambda o: o['x'])
            # Ayni alt satirda iki tane D varsa (ornek: D ve D -> ikincisi aslinda E)
            if len(rs) == 2 and rs[0]['char'] == 'D' and rs[1]['char'] == 'D' and (rs[1]['x'] - rs[0]['x']) > 40:
                rs[1] = dict(rs[1])
                rs[1]['char'] = 'E'
            # Ayni ust satirda A, C, D gibi B atlanmis 3'lu varsa (ornek: B) OCR'da C okunmus)
            if len(rs) == 3 and [o['char'] for o in rs] == ['A', 'C', 'D']:
                rs[1] = dict(rs[1])
                rs[1]['char'] = 'B'
                rs[2] = dict(rs[2])
                rs[2]['char'] = 'C'

            chars_seq = [o['char'] for o in rs]
            if len(rs) >= 3 and (rs[-1]['x'] - rs[0]['x']) > 110 and chars_seq == sorted(chars_seq):
                horizontal_groups.append(rs)
            else:
                remaining_options.extend(rs)

        # Kalan siklari dikey soru bloklarina ayir
        reading = reading_order(remaining_options)
        raw_groups, current, last = [], [], None
        for o in reading:
            if o['char'] == 'A':
                if current:
                    raw_groups.append(current)
                current = [o]
            elif not current:
                current = [o]
            elif o['char'] > last:
                max_dy = 45 if (o.get('bare') or current[-1].get('bare')) else 110
                if abs(o['y'] - current[-1]['y']) > max_dy:
                    raw_groups.append(current)
                    current = [o]
                else:
                    current.append(o)
            elif o['char'] == last:
                pass
            else:
                if current:
                    raw_groups.append(current)
                current = [o]
            last = o['char']
        if current:
            raw_groups.append(current)

        col_groups = []
        side_extras = []
        for g in raw_groups:
            unique_q, seen = [], set()
            for o in sorted(g, key=lambda o: o['char']):
                if o['char'] not in seen:
                    unique_q.append(o)
                    seen.add(o['char'])
            if len(unique_q) >= 3 or (len(unique_q) == 2 and unique_q[0]['char'] == 'A'):
                col_groups.append(unique_q)
            else:
                for o in unique_q:
                    side_extras.append({
                        'char': o['char'],
                        'x': o['x'],
                        'y': o['y'],
                        'w': o.get('w', 12),
                        'h': o.get('h', 12),
                        'used': False,
                    })

        # Yatay ABC gruplarinin altindaki D ve E siklarini ayni sutun icinden bagla
        tagged = [(min(o['y'] for o in g), g) for g in col_groups]

        for hg in horizontal_groups:
            unique_q, seen = [], set()
            for o in sorted(hg, key=lambda o: o['char']):
                if o['char'] not in seen:
                    unique_q.append(o)
                    seen.add(o['char'])

            hg_x0 = min(o['x'] for o in unique_q) - 35
            hg_x1 = max(o['x'] for o in unique_q) + 35
            hg_y = max(o['y'] for o in unique_q)

            for cand in side_extras:
                if cand.get('used'):
                    continue
                c_char = cand.get('char')
                if c_char not in ('D', 'E') or c_char in seen:
                    continue
                dy = cand['y'] - hg_y
                if 6 <= dy <= 32 and hg_x0 <= cand['x'] <= hg_x1:
                    unique_q.append({
                        'char': c_char,
                        'x': cand['x'],
                        'y': cand['y'],
                        'w': cand.get('w', 12),
                        'h': cand.get('h', 12),
                    })
                    seen.add(c_char)
                    cand['used'] = True

            if len(unique_q) >= 2:
                tagged.append((min(o['y'] for o in unique_q), unique_q))
            elif extra_candidates is not None:
                for o in unique_q:
                    extra_candidates.append({
                        'char': o['char'],
                        'x': o['x'],
                        'y': o['y'],
                        'w': o.get('w', 12),
                        'h': o.get('h', 12),
                        'used': False,
                    })

        if extra_candidates is not None:
            for cand in side_extras:
                if not cand.get('used'):
                    extra_candidates.append(cand)

        tagged.sort(key=lambda item: item[0])
        return [item[1] for item in tagged]

    groups = process_side(left_all, True) + process_side(right_all, False)

    for g in groups:
        syns = synthesize_missing_all(g)
        if syns:
            g.extend(syns)
    return groups

def repair_groups(groups, candidates):
    gaps = []
    for g in groups:
        for r in cluster_rows(g, tol=6):
            xs = sorted(o['x'] for o in r)
            gaps += [xs[i + 1] - xs[i] for i in range(len(xs) - 1)]
    med = sorted(gaps)[len(gaps) // 2] if gaps else 60.0
    for g in groups:
        slots = reading_order(g)
        chars = [s['char'] for s in slots]
        if len(slots) == 5 and sorted(chars) == list('ABCDE'):
            for i, s in enumerate(slots):
                if s['char'] != 'ABCDE'[i]:
                    s['char'] = 'ABCDE'[i]
            continue
        missing = [c for c in 'ABCDE' if c not in set(chars)]
        if not missing or len(slots) >= 5:
            continue
        for r in cluster_rows(g, tol=6):
            rs = sorted(r, key=lambda o: o['x'])
            for i in range(len(rs) - 1):
                a, b = rs[i], rs[i + 1]
                if (b['x'] - a['x']) > 1.5 * med and len(missing) == 1:
                    ia, ib = 'ABCDE'.index(a['char']), 'ABCDE'.index(b['char'])
                    if ib - ia == 2 and missing[0] == 'ABCDE'[ia + 1]:
                        nx = (a['x'] + b['x']) / 2
                        g.append({
                            'char': missing[0],
                            'x': nx,
                            'y': (a['y'] + b['y']) / 2,
                            'w': a['w'],
                            'h': a['h'],
                            'estimated': True,
                        })
                        missing = []
        if missing and candidates:
            gx0 = min(o['x'] for o in g) - 15
            gx1 = max(o['x'] for o in g) + 60
            gy0 = min(o['y'] for o in g) - 15
            gy1 = max(o['y'] for o in g) + 45
            avail = [
                c
                for c in candidates
                if not c.get('used') and gx0 <= c['x'] <= gx1 and gy0 <= c['y'] <= gy1
            ]
            if len(avail) == len(missing):
                for c, letter in zip(reading_order(avail), missing):
                    g.append({
                        'char': letter,
                        'x': c['x'],
                        'y': c['y'],
                        'w': c['w'],
                        'h': c['h'],
                        'estimated': True,
                    })
                    c['used'] = True
    return groups

def extract_question_numbers(tokens, groups):
    num_tokens = []
    for t in tokens:
        txt = t['text'].strip()
        normalized = txt.replace('l', '1').replace('I', '1').replace('O', '0')
        if re.match(r'^\d{1,3}$', normalized):
            num_tokens.append({
                'num': int(normalized),
                'x': (t['x0'] + t['x1']) / 2,
                'y': (t['top'] + t['bottom']) / 2,
            })
    for g in groups:
        if not g:
            continue
        a_opt = next((o for o in g if o['char'] == 'A'), g[0])
        best, best_dist = None, float('inf')
        for nt in num_tokens:
            dx = a_opt['x'] - nt['x']
            dy = a_opt['y'] - nt['y']
            if dx >= -10:
                dist = abs(dx) + abs(dy) * 2
                if dist < best_dist:
                    best_dist = dist
                    best = nt
        book_q = best['num'] if best and best_dist < 80 else None
        for o in g:
            o['_book_q'] = book_q

def detect_test_boundaries(all_groups):
    tests = []
    current_test = {'no': 1, 'name': 'Test 1', 'groups': []}
    prev_q = 0
    for g in all_groups:
        book_q = g[0].get('_book_q') if g and isinstance(g[0], dict) else None
        if book_q is not None:
            if book_q <= prev_q and prev_q > 0:
                if current_test['groups']:
                    tests.append(current_test)
                current_test = {
                    'no': len(tests) + 1,
                    'name': f'Test {len(tests) + 1}',
                    'groups': [],
                }
            prev_q = book_q
        current_test['groups'].append(g)
    if current_test['groups']:
        tests.append(current_test)
    return tests

def find_test_headers(tokens, tests):
    HEADER_KEYWORDS = ['DENEME', 'TEST', 'BÖLÜM', 'FASEL', 'SINAV', 'PROVA']
    for test in tests:
        if not test['groups']:
            continue
        first_group = test['groups'][0]
        a_opt = next((o for o in first_group if o['char'] == 'A'), first_group[0])
        header_y_min = a_opt['y'] - 150
        header_y_max = a_opt['y'] - 10
        candidates = []
        for t in tokens:
            if header_y_min <= t['top'] <= header_y_max:
                txt = t['text'].strip().upper()
                if any(kw in txt for kw in HEADER_KEYWORDS):
                    candidates.append(t)
        if candidates:
            candidates.sort(key=lambda t: t['x0'])
            test['name'] = ' '.join(t['text'].strip() for t in candidates)

ocr_engine = None
def get_ocr_engine():
    global ocr_engine
    if not OCR_AVAILABLE:
        return None
    if ocr_engine is None:
        ocr_engine = RapidOCR()
    return ocr_engine

def ocr_extract_options(fitz_doc, page_index):
    engine = get_ocr_engine()
    if engine is None:
        return [], [], []
    page = fitz_doc.load_page(page_index)
    pix = page.get_pixmap(dpi=OCR_DPI)
    tmp_path = os.path.join(tempfile.gettempdir(), "ocr_page.png")
    pix.save(tmp_path)
    result, _ = engine(tmp_path)
    scale = 72.0 / OCR_DPI
    tokens = []
    if result:
        for box, text, score in result:
            txt = text or ""
            xs = [p[0] for p in box]; ys = [p[1] for p in box]
            x0, top = min(xs) * scale, min(ys) * scale
            x1, bottom = max(xs) * scale, max(ys) * scale
            if score and score > 0.35:
                tokens.append({"text": txt, "x0": x0, "x1": x1, "top": top, "bottom": bottom, "score": score})
    opts, cands = build_options(tokens, keep_candidates=True)
    return opts, cands, tokens

def start_server():
    global current_port
    class CustomHandler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=application_path, **kwargs)
        def log_message(self, format, *args):
            pass
        def do_GET(self):
            if self.path.startswith('/current.pdf'):
                if os.path.exists(CURRENT_PDF_PATH):
                    self.send_response(200)
                    self.send_header('Content-type', 'application/pdf')
                    self.send_header('Cache-Control', 'no-cache, no-store, must-revalidate')
                    self.end_headers()
                    with open(CURRENT_PDF_PATH, 'rb') as f:
                        shutil.copyfileobj(f, self.wfile)
                    return
                else:
                    self.send_error(404, "PDF not found")
                    return
            super().do_GET()
    httpd = http.server.HTTPServer(("127.0.0.1", 0), CustomHandler)
    current_port = httpd.server_port
    httpd.serve_forever()

OLLAMA_MODEL = "llava-phi3"

def ollama_extract(img_bytes, prompt):
    try:
        payload = json.dumps({
            "model": OLLAMA_MODEL, "prompt": prompt,
            "images": [base64.b64encode(img_bytes).decode('utf-8')],
            "stream": False, "format": "json",
            "options": {"temperature": 0.1}
        }).encode('utf-8')
        req = urllib.request.Request("http://127.0.0.1:11434/api/generate",
                                     data=payload, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=240) as r:
            return json.loads(r.read().decode('utf-8')).get("response", "")
    except Exception:
        return None


class Api:
    def __init__(self):
        self.window = None
        self._test_blocks_cache = []

    def get_ocr_status(self):
        return {"available": OCR_AVAILABLE}

    def get_library(self):
        try:
            files = [f.replace(".json", "") for f in os.listdir(LIB_DIR) if f.endswith(".json")]
            return {"success": True, "library": files}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def select_and_parse_pdf(self):
        file_types = ('PDF Dosyaları (*.pdf)',)
        try:
            dialog_const = webview.FileDialog.OPEN
        except AttributeError:
            dialog_const = webview.OPEN_DIALOG
        result = self.window.create_file_dialog(dialog_const, allow_multiple=False, file_types=file_types)
        if not result:
            return {"success": False, "error": "Dosya seçimi iptal edildi."}
        pdf_path = result[0]
        base_name = sanitize_filename(os.path.basename(pdf_path).replace(".pdf", "").replace(".PDF", ""))
        try:
            shutil.copy(pdf_path, os.path.join(LIB_DIR, f"{base_name}.pdf"))
            shutil.copy(pdf_path, CURRENT_PDF_PATH)
            all_page_data = []
            all_groups_flat = []
            with pdfplumber.open(pdf_path) as pdf:
                for page_idx, page in enumerate(pdf.pages):
                    tokens_raw = [{"text": w['text'], "x0": w['x0'], "x1": w['x1'],
                                   "top": w['top'], "bottom": w['bottom']}
                                  for w in page.extract_words()]
                    v_lines = []
                    try:
                        for ln in (page.lines or []):
                            if abs(ln['x0'] - ln['x1']) < 2 and abs(ln['bottom'] - ln['top']) > page.height * 0.25:
                                v_lines.append((ln['x0'] + ln['x1']) / 2.0)
                    except Exception:
                        pass
                    options, _ = build_options(tokens_raw)
                    if not options or is_answer_key_page(tokens_raw, options):
                        all_page_data.append({"page": page_idx + 1, "tokens": tokens_raw,
                                              "groups": [], "width": float(page.width)})
                        continue
                    extra_cands = []
                    groups = repair_groups(
                        group_options_into_questions(
                            options, page.width, extra_cands, tokens=tokens_raw, vertical_lines=v_lines
                        ),
                        extra_cands,
                    )
                    all_page_data.append({"page": page_idx + 1, "tokens": tokens_raw,
                                          "groups": groups, "width": float(page.width)})
                    all_groups_flat.extend(groups)

            for pd in all_page_data:
                if pd['groups']:
                    extract_question_numbers(pd['tokens'], pd['groups'])
            tests = detect_test_boundaries(all_groups_flat)
            for pd in all_page_data:
                find_test_headers(pd['tokens'], tests)

            global_q = 1
            test_lookup = {}
            for test in tests:
                for local_idx, g in enumerate(test['groups']):
                    for opt in g:
                        opt['parent_question'] = global_q
                        opt['test_no'] = test['no']
                        opt['test_name'] = test['name']
                        opt['local_q'] = local_idx + 1
                    test_lookup[str(global_q)] = {
                        'test_no': test['no'], 'test_name': test['name'],
                        'local_q': local_idx + 1,
                        'book_q': g[0].get('_book_q') if g and isinstance(g[0], dict) else None
                    }
                    global_q += 1

            data = []
            for pd in all_page_data:
                page_data = {"page": pd['page'], "width": pd['width'], "choices": []}
                for g in pd['groups']:
                    page_data['choices'].extend(g)
                data.append(page_data)

            clean_tests = [{"no": t["no"], "name": t["name"], "total_questions": len(t["groups"])} for t in tests]
            package = {"jsonData": data, "answerKey": {}, "userAnswers": {},
                       "tests": clean_tests, "testLookup": test_lookup}
            with open(os.path.join(LIB_DIR, f"{base_name}.json"), "w", encoding="utf-8") as f:
                json.dump(package, f, indent=4, ensure_ascii=False)
            empty_pages = sum(1 for d in data if not d["choices"])
            return {"success": True, "bookName": base_name, "ocrAvailable": OCR_AVAILABLE, "emptyPages": empty_pages}
        except Exception as e:
            return {"success": False, "error": f"PDF işlenirken hata: {str(e)}"}

    def ocr_parse_page(self, page_num, start_q):
        try:
            if not OCR_AVAILABLE:
                return {"success": False, "error": "RapidOCR kurulu değil."}
            page_num, start_q = int(page_num), int(start_q)
            now = time.time()
            if now - OCR_DEBUG_LAST[0] > 120:
                OCR_DEBUG.clear()
            OCR_DEBUG_LAST[0] = now
            OCR_DEBUG_ACTIVE[0] = True
            if get_ocr_engine() is None:
                return {"success": False, "error": "OCR motoru başlatılamadı."}
            doc = fitz.open(CURRENT_PDF_PATH)
            if page_num < 1 or page_num > doc.page_count:
                return {"success": False, "error": f"Geçersiz sayfa."}
            options, candidates, ocr_tokens = ocr_extract_options(doc, page_num - 1)
            width = doc.load_page(page_num - 1).rect.width
            doc.close()
            if is_answer_key_page(ocr_tokens, options):
                OCR_DEBUG_ACTIVE[0] = False
                dbg_flush()
                return {"success": True, "choices": [], "next_q": start_q, "questions": 0}
            groups = repair_groups(
                group_options_into_questions(options, width, candidates, tokens=ocr_tokens),
                candidates
            )
            choices, q = [], start_q
            for g in groups:
                for opt in g:
                    opt['parent_question'] = q
                    choices.append(opt)
                q += 1
            OCR_DEBUG_ACTIVE[0] = False
            dbg_flush()
            return {"success": True, "choices": choices, "next_q": q, "questions": len(groups)}
        except Exception as e:
            OCR_DEBUG_ACTIVE[0] = False
            dbg_flush()
            return {"success": False, "error": str(e)}

    def load_book_data(self, book_name):
        try:
            book_name = sanitize_filename(book_name)
            pdf_source = os.path.join(LIB_DIR, f"{book_name}.pdf")
            if os.path.exists(pdf_source):
                shutil.copy(pdf_source, CURRENT_PDF_PATH)
            with open(os.path.join(LIB_DIR, f"{book_name}.json"), "r", encoding="utf-8") as f:
                content = json.load(f)
            return {"success": True, "data": content}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def save_book_data(self, book_name, data_string):
        try:
            book_name = sanitize_filename(book_name)
            parsed = json.loads(data_string)
            if not isinstance(parsed, dict) or 'jsonData' not in parsed:
                return {"success": False, "error": "Geçersiz veri formatı."}
            with open(os.path.join(LIB_DIR, f"{book_name}.json"), "w", encoding="utf-8") as f:
                json.dump(parsed, f, indent=4, ensure_ascii=False)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def export_txt(self, book_name, content):
        try:
            book_name = sanitize_filename(book_name)
            file_path = os.path.join(ANS_DIR, f"{book_name}_cevaplar.txt")
            with open(file_path, "w", encoding="utf-8") as f:
                f.write(content)
            return {"success": True}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def extract_key_with_ai(self, page_num):
        try:
            page_num = int(page_num)
            if not os.path.exists(CURRENT_PDF_PATH):
                return {"success": False, "error": "Açık bir PDF bulunamadı."}
            GEMINI_API_KEY = get_gemini_key()
            if not GEMINI_API_KEY:
                return {"success": False, "error": "API anahtarı bulunamadı!"}
            genai.configure(api_key=GEMINI_API_KEY)
            doc = fitz.open(CURRENT_PDF_PATH)
            if page_num < 1 or page_num > doc.page_count:
                return {"success": False, "error": f"Geçersiz sayfa."}
            page = doc.load_page(page_num - 1)
            pix = page.get_pixmap(dpi=200)
            img_bytes = pix.tobytes("png")
            doc.close()

            prompt_gemini = """Bu sayfalardaki cevapları çıkar.
            Sadece sayfada açıkça yer alan cevapları/cevap anahtarını oku; soruları kendin çözme veya tahmin üretme. Sayfada cevap yoksa boş test_blocks döndür.

            Yazım örnekleri:
            - "1-a", "1.a", "1: A", "cevap a", "Cevap: B" gibi ifadeleri soru numarası ve büyük harf şık (A-E) olarak eşleştir.
            - Numara yazmadan sadece ardışık şıklar ("a, b, c, d" veya "A B C D") verilmişse 1'den başlayarak sırayla numaralandır.
            - Sayfada birden fazla test/deneme/bölüm bloğu varsa her bloğu kendi içinde bağımsız (1'den başlayarak) oku.

            SADECE geçerli JSON döndür. Açıklama veya markdown kullanma.
            Format:
            {"test_blocks": [{"name": "Test 1", "answers": {"1": "A", "2": "B"}}]}"""

            prompt_ollama = """Bu sayfalardaki cevapları çıkar. Sadece sayfada yazan cevapları oku, soru çözme.
            "1-a", "1.a", "cevap a" veya numarasız "a, b, c" dizilimlerini {"1": "A", "2": "B"} formatına çevir.
            Sadece JSON döndür:
            {"test_blocks": [{"name": "Test 1", "answers": {"1": "A", "2": "B"}}]}"""

            motor = "Gemini"
            gemini_hata = None

            def _gemini_call(model, payload, box):
                try:
                    box['r'] = model.generate_content(payload)
                except Exception as e:
                    box['e'] = e

            MODELLER = ['gemini-4-hydrogen', 'gemini-3.8-flash', 'gemini-3.5-flash-lite']
            raw_text, son_hata = None, None
            payload = [prompt_gemini, {"mime_type": "image/png", "data": img_bytes}]
            for model_adi in MODELLER:
                try:
                    model = genai.GenerativeModel(model_adi)
                    box = {}
                    t = threading.Thread(target=_gemini_call, args=(model, payload, box), daemon=True)
                    t.start()
                    t.join(timeout=40)
                    if t.is_alive():
                        son_hata = f"{model_adi}: zaman aşımı"
                        continue
                    if 'e' in box:
                        son_hata = str(box['e'])
                        continue
                    raw_text = box['r'].text
                    break
                except Exception as e:
                    son_hata = str(e)
                    continue

            if raw_text is None:
                gemini_hata = son_hata
                try:
                    raw_text = ollama_extract(img_bytes, prompt_ollama)
                    motor = "Ollama"
                except Exception as oe:
                    son_hata = str(oe)
                    raw_text = None
                if raw_text is None:
                    return {"success": False, "error": f"Gemini: {gemini_hata} | Ollama: {son_hata or 'erişilemedi'}"}

            try:
                with open(os.path.join(base_data_dir, "ai_debug.txt"), "w", encoding="utf-8") as dbg_f:
                    dbg_f.write(f"Sayfa: {page_num}\nMOTOR: {motor}\n--- AI HAM YANIT ---\n{raw_text}\n")
            except Exception:
                pass

            cleaned_raw = re.sub(r'^```(?:json)?\s*|\s*```$', '', raw_text.strip(), flags=re.IGNORECASE | re.MULTILINE)
            match = re.search(r'\{.*\}', cleaned_raw, re.DOTALL)
            if not match:
                return {"success": False, "error": "AI cevap anahtarı bulamadı."}
            parsed = json.loads(match.group(0))

            test_blocks = parsed.get('test_blocks', []) if isinstance(parsed, dict) else []
            cleaned_blocks = []
            for idx, tb in enumerate(test_blocks, start=1):
                if not isinstance(tb, dict) or 'answers' not in tb:
                    continue
                answers = {}
                raw_answers = tb['answers']

                if isinstance(raw_answers, list):
                    seq_num = 1
                    for item in raw_answers:
                        if isinstance(item, str):
                            m_pair = re.search(r'(\d+)\s*[-.:)]?\s*([A-Ea-e])\b', item)
                            if m_pair:
                                answers[m_pair.group(1)] = m_pair.group(2).upper()
                                seq_num = int(m_pair.group(1)) + 1
                            else:
                                letters = [ch for ch in item.upper() if ch in "ABCDE"]
                                if letters:
                                    answers[str(seq_num)] = letters[-1]
                                    seq_num += 1
                elif isinstance(raw_answers, dict):
                    seq_num = 1
                    for k, v in raw_answers.items():
                        if v is None:
                            continue
                        v_str = str(v).strip()
                        letters = [ch for ch in v_str.upper() if ch in "ABCDE"]
                        k_num = re.search(r'\d+', str(k))
                        if letters:
                            q_key = k_num.group(0) if k_num else str(seq_num)
                            answers[q_key] = letters[-1]
                            seq_num = int(q_key) + 1

                if answers:
                    block_name = str(tb.get('name') or f"Test {idx}").strip()
                    cleaned_blocks.append({'name': block_name, 'answers': answers})

            for cb in cleaned_blocks:
                self._test_blocks_cache.append(cb)

            if not cleaned_blocks:
                return {"success": False, "error": "AI geçerli cevap çıkaramadı."}

            return {"success": True, "test_blocks": cleaned_blocks,
                    "cached_blocks": len(self._test_blocks_cache), "motor": motor}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def apply_test_structure(self, book_name):
        try:
            book_name = sanitize_filename(book_name)
            if not self._test_blocks_cache:
                return {"success": False, "error": "Henüz AI'dan test bilgisi alınmadı. Önce cevap anahtarını okutun."}

            json_path = os.path.join(LIB_DIR, f"{book_name}.json")
            if not os.path.exists(json_path):
                return {"success": False, "error": "Kitap bulunamadı."}

            with open(json_path, "r", encoding="utf-8") as f:
                book_data = json.load(f)

            test_blocks = self._test_blocks_cache

            all_questions = set()
            for page in book_data.get("jsonData", []):
                for ch in page.get("choices", []):
                    pq = ch.get("parent_question")
                    if pq is not None:
                        all_questions.add(int(pq))

            total_questions = max(all_questions) if all_questions else 0
            if total_questions == 0:
                return {"success": False, "error": "Kitapta soru bulunamadı."}

            answer_key = {}
            tests_meta = []
            cursor = 1

            for block in test_blocks:
                block_name = block.get('name', f'Test {len(tests_meta)+1}')
                block_answers = block.get('answers', {})
                block_size = len(block_answers)

                if block_size == 0:
                    continue

                test_no = len(tests_meta) + 1
                start_q = cursor
                end_q = cursor + block_size - 1

                for local_q_str, letter in block_answers.items():
                    local_q = int(local_q_str)
                    global_q = start_q + local_q - 1
                    answer_key[str(global_q)] = letter

                tests_meta.append({
                    "no": test_no,
                    "name": block_name,
                    "start_q": start_q,
                    "end_q": end_q,
                    "total_questions": block_size,
                    "ai_verified": True
                })

                cursor = end_q + 1

            book_data['answerKey'] = answer_key
            book_data['tests'] = tests_meta

            test_lookup = {}
            for t in tests_meta:
                for gq in range(t['start_q'], t['end_q'] + 1):
                    test_lookup[str(gq)] = {
                        "test_no": t["no"],
                        "test_name": t["name"],
                        "local_q": gq - t["start_q"] + 1
                    }
            book_data['testLookup'] = test_lookup

            with open(json_path, "w", encoding="utf-8") as f:
                json.dump(book_data, f, indent=4, ensure_ascii=False)

            self._test_blocks_cache = []

            return {
                "success": True,
                "assigned": len(answer_key),
                "tests_count": len(tests_meta),
                "tests": [{"name": t["name"], "total": t["total_questions"]} for t in tests_meta]
            }
        except Exception as e:
            return {"success": False, "error": str(e)}


if __name__ == '__main__':
    print(">>> Dijital Optik v9 — Test Bazlı AI Motoru AKTİF")
    threading.Thread(target=start_server, daemon=True).start()
    while current_port is None:
        time.sleep(0.1)
    window_width, window_height = 1300, 850
    center_x, center_y = None, None
    if platform.system() == "Windows":
        try:
            user32 = ctypes.windll.user32
            class RECT(ctypes.Structure):
                _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                            ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
            rect = RECT()
            user32.SystemParametersInfoW(48, 0, ctypes.byref(rect), 0)
            work_width = rect.right - rect.left
            work_height = rect.bottom - rect.top
            center_x = int(rect.left + (work_width / 2) - (window_width / 2))
            center_y = int(rect.top + (work_height / 2) - (window_height / 2))
            if center_y < rect.top:
                center_y = rect.top + 10
        except Exception:
            pass
    api = Api()
    window = webview.create_window(
        'Dijital Optik - Akıllı Kütüphane PRO',
        f'http://127.0.0.1:{current_port}/index.html',
        width=window_width, height=window_height, x=center_x, y=center_y)
    api.window = window
    window.expose(
        api.get_library, api.select_and_parse_pdf, api.load_book_data,
        api.save_book_data, api.export_txt, api.extract_key_with_ai,
        api.ocr_parse_page, api.get_ocr_status, api.apply_test_structure)
    webview.start(debug=False)
    if os.path.exists(CURRENT_PDF_PATH):
        try:
            os.remove(CURRENT_PDF_PATH)
        except Exception:
            pass
