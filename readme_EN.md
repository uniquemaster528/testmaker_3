# 🎯 Dijital Optik — Smart Test Library PRO

A desktop application that transforms PDF-based test books into **smart digital optical answer sheets**. Load your PDF book; the engine automatically detects multiple-choice options, filters out answer keys and solution pages, lets you mark your answers interactively, extracts the answer key via AI on a per-test basis, and calculates your net score instantly.

---

## ✨ Features

- 📚 **Persistent Library:** Import books once; coordinates and user progress are safely stored in `APPDATA`.
- 🔍 **Hybrid Option Detection:** Uses `pdfplumber` for text-based PDFs and high-resolution (300 DPI) `RapidOCR` for scanned documents.
- 🚫 **Smart Solution & Answer Key Filter:** Automatically detects and skips answer key tables and solution pages (`ÇÖZÜM`, `CEVAP:`, lowercase sub-headings) to prevent false bounding boxes.
- 🛡️ **Advanced Repair Engine (v9):** Recognizes vertical, single-row horizontal (`A B C D E`), and `3+2` (`ABC / DE`) layouts, synthesizing missing choices from surrounding geometry (dashed boxes = estimated).
- 🤖 **Test-Based AI Answer Key Extraction:** Uses Gemini Vision (`gemini-4-hydrogen`, `gemini-3.8-flash`, `gemini-3.5-flash-lite`) with local `Ollama` (`llava-phi3`) fallback to parse each exam/test block independently.
- ⏳ **Exam Simulation & Focus Mode:** Built-in timer, automatic grading, and a Focus Mode that locks everything except your wrong answers for targeted review.
- 🎤 **Voice Input & God Mode:** Mark answers via voice commands and manually add, delete, or shift choice hitboxes when needed.
- 💾 **Auto-Save + TXT Export:** Instant progress saving and plain-text answer backup/export.

---

## 🧠 How the Detection Pipeline Works

### 1) Token Hunter (`build_options`)
Processes raw words from `pdfplumber` or `RapidOCR`:
- Normalizes uppercase choice markers (`A–E`) and common OCR misreads (`Ç)→C`, `G)→C`, `(→C`, `O)→C`) via `CHOICE_CHAR_MAP`, while ignoring lowercase sub-items (`a) b) c)`) found in solution explanations.
- `merge_split_tokens` reunites separated `E` + `)` tokens and clamps bounding box widths so hitboxes stay tightly aligned over the choice letter.

### 2) Solution & Answer Key Shield (`is_answer_key_page`)
Before parsing choices on a page, it checks for:
- Header keywords such as `CEVAP ANAHTARI`, `CEVAPLAR`, `ÇÖZÜM`, `ÇÖZÜMLER`,
- Multiple `CEVAP: A` / `CEVAP B` solution badges or dense `1-A`, `2.B` answer pairs,
- High density of unpunctuated bare letters typical of answer tables.

### 3) Logo Shield & Dynamic Column Splitter (`compute_split_x`)
- Detects vertical divider lines or finds the cleanest vertical whitespace corridor (`0.44 – 0.58` page width band) to separate left and right columns without cross-column merging.
- Re-attaches `D` and `E` options from wide single-row horizontal questions (`A B C D E`) back to their left-column parent question.

### 4) Geometry-Based Repair Engine (`synthesize_missing_all` & `repair_groups`)
- **Vertical Single Column:** Measures row spacing (`dy`) or wide multi-line spans (`52–85` units) to interpolate missing letters evenly.
- **Single-Row Horizontal (`A B C D E`):** Extrapolates missing trailing choices (`D`, `E`) along the same horizontal baseline.
- **3+2 Grid (`ABC` top, `DE` bottom):** Synthesizes `D` and `E` coordinates centered beneath the top row.

---

## 🤖 AI Answer Key Extraction

- Renders target pages at **200 DPI** PNG and sends them to the vision pipeline.
- **Model Fallback Chain:** `gemini-4-hydrogen` → `gemini-3.8-flash` → `gemini-3.5-flash-lite` (40s timeout guard). Automatically falls back to local **Ollama (`llava-phi3`)** if offline or unreachable.
- **Per-Test Mapping (`apply_test_structure`):** Parses each test block independently starting from question `1` and maps answers to their exact global question ranges (`start_q` – `end_q`).
- API keys are never hardcoded; loaded from `AppData/Roaming/DijitalOptikPro/gemini_key.txt` or the `GEMINI_API_KEY` environment variable.

---

## 🗂️ Data Architecture

| Path | Contents |
| ---- | -------- |
| `AppData/Roaming/DijitalOptikPro/kayitli_testler/` | Stored PDF books and JSON coordinate/answer data |
| `AppData/Roaming/DijitalOptikPro/cevaplar/` | Exported `.txt` answer backups |
| `AppData/Roaming/DijitalOptikPro/gemini_key.txt` | Gemini API key |
| `AppData/Roaming/DijitalOptikPro/ocr_debug.txt` | OCR coordinate & detection diagnostic log |
| `AppData/Roaming/DijitalOptikPro/ai_debug.txt` | Raw AI response diagnostic log |

---

## ⚙️ Installation & Usage

```bash
pip install pywebview pdfplumber pymupdf google-generativeai
pip install rapidocr-onnxruntime   # optional local OCR for scanned PDFs
python app.py
```

---

## 🏁 Milestones

| Version | Highlights |
| ------- | ---------- |
| **v1.0** | Security + APPDATA storage architecture + core optical engine |
| **v1.1** | Local PDF.js (3.11.174 UMD) integration |
| **v1.2** | Field-verified AI answer key extraction |
| **v1.3** | Hybrid RapidOCR scanning support |
| **v1.4** | White-corridor dynamic column splitter |
| **v1.5** | Watermark/logo shield + full-width `）` punctuation support |
| **v1.6** | Black-box diagnostic logging (`ocr_debug.txt`, `ai_debug.txt`) |
| **v1.7** | Template-free reading-order grouping |
| **v1.8** | Signature-based coordinate synthesis |
| **v1.9** | Per-test AI block mapping, single-row horizontal & wide-span vertical repair, solution/answer-key page filter |

*Crafted line by line through human-AI detective work.* ❤️