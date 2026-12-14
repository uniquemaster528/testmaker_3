import json
import os
import sys
import importlib.util
import pdfplumber

BASE = os.path.join(os.environ.get('APPDATA', '.'), "DijitalOptikPro")
LIB = os.path.join(BASE, "kayitli_testler")

APP_DIR = os.path.dirname(os.path.abspath(__file__))

def load_app_module():
    candidates = [
        os.path.join(APP_DIR, "app.py"),
        os.path.join(APP_DIR, "app.py"),
        os.path.join(APP_DIR, "app.py"),
    ]
    for path in candidates:
        if os.path.exists(path):
            spec = importlib.util.spec_from_file_location("dijital_optik_app", path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod, os.path.basename(path)
    raise FileNotFoundError("app_4_updated.py / app_4.py / app_3.py bulunamadı.")

app_mod, loaded_name = load_app_module()
print(f">>> Kullanılan motor: {loaded_name}")

dosya = input("Kitap adı (kütüphanedeki adı, uzantısız): ").strip()
sayfa = int(input("Sayfa no: "))

pdf_path = os.path.join(LIB, dosya + ".pdf")
with pdfplumber.open(pdf_path) as pdf:
    page = pdf.pages[sayfa - 1]
    raw_words = page.extract_words()
    tokens_raw = [
        {
            "text": w["text"],
            "x0": w["x0"],
            "x1": w["x1"],
            "top": w["top"],
            "bottom": w["bottom"],
        }
        for w in raw_words
    ]

    merged = app_mod.merge_split_tokens(tokens_raw)
    options, candidates = app_mod.build_options(merged, keep_candidates=True)
    extra_cands = []
    split_x = app_mod.compute_split_x(options, page.width)

    raw_groups = app_mod.group_options_into_questions(options, page.width)
    all_cands = list(candidates) + list(extra_cands)
    repaired_groups = app_mod.repair_groups(raw_groups, all_cands)
    app_mod.extract_question_numbers(tokens_raw, repaired_groups)

    print("\n=== 1) ALGILANAN ŞIK BELİRTEÇLERİ (build_options) ===")
    for o in options:
        est = " [TAHMİN]" if o.get("estimated") else ""
        print(f"  {o['char']}  x={o['x']:>6.1f} y={o['y']:>6.1f}{est}")

    print(f"\n=== 2) SÜTUN ÇİZGİSİ (compute_split_x): x = {split_x:.1f} ===")

    print("\n=== 3) GRUPLAMA VE ONARIM SONUCU (group_options_into_questions + repair_groups) ===")
    for i, g in enumerate(repaired_groups, 1):
        chars_str = "".join(o["char"] for o in sorted(g, key=lambda x: x["char"]))
        est_chars = "".join(o["char"] for o in g if o.get("estimated"))
        book_q = g[0].get("_book_q") if g and isinstance(g[0], dict) else None
        est_info = f" (tahmini: {est_chars})" if est_chars else ""
        print(f"  Grup {i} [kitap_no={book_q}]: {chars_str}{est_info}")

    if extra_cands:
        print("\n=== 3b) ELENEN / ADAY KALAN KISA ŞIKLAR (extra_candidates) ===")
        for c in extra_cands:
            used_str = "kullanıldı" if c.get("used") else "kullanılmadı"
            print(f"  {c.get('char','?')}  x={c['x']:>6.1f} y={c['y']:>6.1f} ({used_str})")

    jp = os.path.join(LIB, dosya + ".json")
    if os.path.exists(jp):
        with open(jp, encoding="utf-8") as f:
            data = json.load(f)
        pd = next((p for p in data.get("jsonData", []) if p.get("page") == sayfa), None)
        if pd:
            print("\n=== 4) KAYITLI JSON'DAKİ GERÇEK SONUÇ ===")
            seen = {}
            for c in pd.get("choices", []):
                seen.setdefault(str(c["parent_question"]), []).append(c["char"])
            for q, chars in sorted(seen.items(), key=lambda kv: int(kv[0])):
                print(f"  Soru {q}: {''.join(sorted(chars))}")

    print("\n=== 5) EKSİK HARF BÖLGESİNDEKİ HAM KELİMELER ===")
    for i, g in enumerate(repaired_groups, 1):
        have = set(o["char"] for o in g)
        missing = [c for c in "ABCDE" if c not in have]
        if missing and g:
            ymin = min(o["y"] for o in g)
            ymax = max(o["y"] for o in g)
            print(f"\n  Grup {i} eksik: {missing} → bölgedeki ham kelimeler:")
            for w in raw_words:
                if ymin - 6 <= w["top"] <= ymax + 30:
                    print(f"    '{w['text']}'  x={w['x0']:>6.1f} y={w['top']:>6.1f}")

input("\nÇıktıyı kopyala, Enter'a bas...")
