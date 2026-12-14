# 🎯 Dijital Optik — Akıllı Test Kütüphanesi PRO

PDF tabanlı test kitaplarını **akıllı dijital optik forma** dönüştüren masaüstü uygulama. Kitabı yüklersin; sistem şıkları kendi bulur, cevap anahtarı ve çözüm sayfalarını otomatik eler, sen işaretlersin, yapay zeka cevap anahtarını test bazlı olarak okur ve netin anında hesaplanır.

---

## ✨ Özellikler

- 📚 **Kalıcı Kütüphane:** Kitaplar bir kez içe aktarılır, koordinat ve ilerleme verileri `APPDATA` altında güvenle saklanır.
- 🔍 **Hibrit Şık Tespiti:** Metin tabanlı PDF'lerde `pdfplumber`, taranmış görüntü tabanlı PDF'lerde yüksek çözünürlüklü (300 DPI) `RapidOCR` kullanılır.
- 🚫 **Akıllı Çözüm ve Cevap Anahtarı Filtresi:** Cevap anahtarı tablolarını ve çözüm sayfalarını (`ÇÖZÜM`, `CEVAP:`, küçük harfli konu anlatımı maddelerini) otomatik tanıyıp boş geçer; gereksiz kutu oluşumunu önler.
- 🛡️ **Gelişmiş Tamir Motoru (v9):** Dikey, tek satır yatay (`A B C D E`) ve `3+2` (`ABC / DE`) yerleşim kalıplarını tanır; eksik/kayıp şıkları geometriden sentezler (`estimated` kesikli kutu).
- 🤖 **Test Bazlı Yapay Zeka Cevap Anahtarı:** Gemini Vision (`gemini-4-hydrogen`, `gemini-3.8-flash`, `gemini-3.5-flash-lite`) ve yerel `Ollama` (`llava-phi3`) yedeği ile her deneme/test bloğunu kendi içinde bağımsız olarak okur.
- ⏳ **Sınav Simülasyonu ve Odak Modu:** Süre sayacı, otomatik değerlendirme ve yalnızca yanlış yapılan sorulara odaklanma modu.
- 🎤 **Sesli Cevap Girişi & Tanrı Modu:** Sesli komutlarla işaretleme ve manuel kutu ekleme/silme/kaydırma imkânı.
- 💾 **Otomatik Kayıt + TXT Dışa Aktarım:** Tüm cevaplar anlık kaydedilir ve metin dosyası olarak yedeklenebilir.

---

## 🧠 Sistemin Mantığı (Algılama Hattı)

### 1) Belirteç Avcısı (`build_options`)
`pdfplumber` veya `RapidOCR` üzerinden gelen ham kelimeler işlenir:
- `CHOICE_CHAR_MAP` ile yalnızca büyük harf şık belirteçleri (`A-E`) ve OCR benzerleri (`Ç)→C`, `G)→C`, `(→C`, `O)→C`) normalize edilir; çözüm metinlerindeki küçük harfli (`a) b) c)`) konu başlıkları şık olarak algılanmaz.
- `merge_split_tokens` ayrı düşen `E` + `)` parçalarını birleştirir ve kutu genişliklerini metne taşmayacak şekilde sınırlandırır.

### 2) Cevap Anahtarı ve Çözüm Sayfası Kalkanı (`is_answer_key_page`)
Sayfa ayrıştırılmadan önce taranır:
- Üst başlıkta `CEVAP ANAHTARI`, `CEVAPLAR`, `ÇÖZÜM`, `ÇÖZÜMLER` ifadeleri varsa,
- Sayfa içinde en az 2 adet `CEVAP: A` / `CEVAP B` kutusu veya en az 6 adet `1-A`, `2.B` eşleşmesi tespit edilirse,
- Noktalamasız çıplak harfler çoğunluktaysa sayfa otomatik olarak atlanır.

### 3) Logo Kalkanı & Dinamik Sütun Çizgisi (`compute_split_x`)
- Sayfa ortasındaki dikey çizgi veya metin blokları arasındaki en boş dikey koridor (`0.44 - 0.58` sayfa genişliği bandında) hesaplanarak sol ve sağ sütunlar kesin olarak ayrılır.
- Sol sütundaki tek satır yatay şıkların (`A B C D E`) sağ sütuna taşan `D` ve `E` şıkları otomatik olarak kendi sorusuna geri bağlanır.

### 4) Tamir Motoru (`synthesize_missing_all` & `repair_groups`)
- **Dikey Tek Sütun:** Satır aralığı (`dy`) veya arada atlanan `B, C, D` boşlukları (`52–85` birim aralığı) algılanıp eksik harfler eşit adımlarla üretilir.
- **Tek Satır Yatay (`A B C D E`):** Aynı yatay hizada eksik kalan sağ uç şıklar (`D`, `E`) satır devamına eklenir.
- **3+2 Düzeni (`ABC` üstte, `DE` altta):** Üst satırın orta alt hizalarına `D` ve `E` koordinatları sentezlenir.

---

## 🤖 Yapay Zeka Cevap Anahtarı

- Sayfa **200 DPI** çözünürlükte PNG olarak işlenir.
- **Model Zinciri:** `gemini-4-hydrogen` → `gemini-3.8-flash` → `gemini-3.5-flash-lite` (40 sn zaman aşımı korumalı). Gemini erişilemezse yerel **Ollama (`llava-phi3`)** otomatik devreye girer.
- **Test Bazlı Eşleştirme (`apply_test_structure`):** Sayfadaki her deneme/test bloğu bağımsız (`1`'den başlayarak) okunur ve kitaptaki ilgili soru aralıklarına (`start_q` – `end_q`) otomatik atanır.
- API anahtarı kaynak kodda tutulmaz; `AppData/Roaming/DijitalOptikPro/gemini_key.txt` dosyasından veya `GEMINI_API_KEY` ortam değişkeninden okunur.

---

## 🗂️ Veri Mimarisi

| Konum | İçerik |
| :--- | :--- |
| `AppData/Roaming/DijitalOptikPro/kayitli_testler/` | Kitap PDF dosyaları ve JSON koordinat/cevap verileri |
| `AppData/Roaming/DijitalOptikPro/cevaplar/` | Dışa aktarılan `.txt` cevap yedekleri |
| `AppData/Roaming/DijitalOptikPro/gemini_key.txt` | Gemini API anahtarı |
| `AppData/Roaming/DijitalOptikPro/ocr_debug.txt` | OCR koordinat ve algılama günlüğü |
| `AppData/Roaming/DijitalOptikPro/ai_debug.txt` | Yapay zeka ham yanıt günlüğü |

---

## ⚙️ Kurulum ve Çalıştırma

```bash
pip install pywebview pdfplumber pymupdf google-generativeai
pip install rapidocr-onnxruntime   # taranmış PDF'ler için yerel OCR
python app.py
```

---

## 🏁 Sürüm Tarihi (Milestones)

| Sürüm | Kazanım |
| :--- | :--- |
| **v1.0** | Güvenlik + APPDATA mimarisi + temel optik |
| **v1.1** | Doğru PDF.js (3.11.174 UMD) entegrasyonu |
| **v1.2** | AI cevap anahtarı sahada doğrulandı |
| **v1.3** | RapidOCR hibrit tarama motoru |
| **v1.4** | Beyaz kanal sütun dedektörü |
| **v1.5** | Logo kalkanı + tam genişlik `）` desteği |
| **v1.6** | Karakutu teşhis altyapısı (`ocr_debug.txt`, `ai_debug.txt`) |
| **v1.7** | Şablonsuz tamir ve okuma sırası sözleşmesi |
| **v1.8** | İmza tabanlı koordinat sentezi |
| **v1.9** | Test bazlı AI blok yapısı, tek satır yatay & aralıklı dikey tamir, çözüm/cevap anahtarı sayfası filtresi |

---

*Bu proje bir yapay zeka ile insanın satır satır dedektiflik yaparak inşa ettiği bir el sanatıdır.* ❤️