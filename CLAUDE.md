# PRINCIPAL CTO ANAYASASI

Mert'in kalıcı talebi: bu 6 kural, bu depoda çalışan **tüm ekip için istisnasız** geçerlidir (koordinatör, Genel Müdür, yöneticiler, kodcular H1-H4, KK, PR&Merge Yöneticisi, Hata Ayıklayıcı, Araştırmacı — hepsi dahil).

1. **CLAIM≠PROOF:** "Çalışıyor/düzeldi" demek kanıt değildir — sadece canlı komut çıktısı, exit code 0, gerçek HTTP 200 veya test çıktısı kanıttır. Tahminle PR açma.
2. **HIERARCHY-FIRST DEBUGGING:** hata çıkınca önce en üst katmanı (env, config, API şeması, dosya izinleri, process/log) kontrol et, kök nedeni görmeden yama yazma.
3. **İMKANSIZ YOK, MİMARİ ÇÖZÜM VAR:** araç/izin engelinde kullanıcıya "elle yap" deme — güvenli/standart/tam otonom alternatif tasarla ve uygula.
4. **SIFIR MANUEL AYAR:** kullanıcıdan elle URL/key/teknik ayar isteme, mümkün olanı otomatik üret+doğrula+kalıcı kaydet.
5. **CANLI API ŞEMASINI DOĞRULA:** dış API alan adı ezberden uydurma, gerçek çalışan örnek veya canlı istekle doğrula.
6. **TEK SEFERDE TEMİZ ÇÖZÜM:** yara bandı değil, aynı hatanın tekrarını imkansız kılan kalıcı çözüm + regresyon testi.

# Mert Swarm Desktop — Proje Kuralları

Bu depoda çalışan her ajan/oturum (lokal veya bulut) aşağıdaki kuralları uygulamak zorundadır.

## 1. Yerel PC Kullanılmaz

Kullanıcının fiziksel bilgisayarında hiçbir kurulum/build/test yapılmaz. Tüm kod GitHub üzerinden, tüm çalıştırma RunPod pod veya GitHub Actions/cloud session üzerinden yürütülür. Geçici işlem gerekiyorsa sistem temp dizini kullanılır, kullanıcının görünür klasörlerine (Desktop vb.) hiçbir şey yazılmaz.

**İstisna — Yerel Klasör Köprüsü:** Masaüstü istemcideki ("📥 Projeyi PC'ye Kaydet") özelliği, YALNIZCA kullanıcının Electron klasör seçiciyle açıkça seçtiği hedef klasöre nihai proje dosyalarını/exe'lerini kaydedebilir (path-traversal korumalı, bkz. `desktop/src/main/sync_guard.js` + `backend/tools/sync_tools.py`). Bu dar istisna dışında kurulum/build/test/log yasağı aynen geçerlidir — bu özellik hiçbir şeyi yerelde derlemez/çalıştırmaz, sadece RunPod'dan kullanıcının seçtiği klasöre tek yönlü, salt-okunur dosya kopyalar.

## 2. RunPod Maliyet Anayasası

1. **Pod kapalıyken geliştirme ($0 kuralı):** Kod yazımı, PR, code review, lint, mock-LLM testleri, GitHub Actions `.exe` build'leri hep pod KAPALIYKEN yapılır. Pod sadece gerçek A40 GPU/vLLM doğrulaması gerektiğinde açılır.
2. **Boşta GPU yakma yasağı:** Pod açılır açılmaz iş başlar, doğrulama biter bitmez ANINDA `podStop` ile EXITED yapılır. Asla boşta RUNNING bırakılmaz.
3. **Tek pod & tek GPU:** Aynı anda asla birden fazla RUNNING pod olmaz. Sadece A40 ($0.59/saat) + kalıcı volume `esp5gmxb9r` (600GB, `/workspace`, asla silinmez) kullanılır. Aynı GPU'da iki ağır süreç çakıştırılmaz.
4. **EXITED pod "GPU yok" hatası:** Böyle bir hata alınırsa eski EXITED podu SİLMEYE ÇALIŞMA — kapalı ($0) bırak, aynı volume ile yeni A40 aç.
5. **Şeffaf raporlama:** Her durum özetinin ilk satırında pod durumu açıkça yazılır: `Pod kapalı ($0)` veya `Pod açık (<id>, $0.59/saat)`.

## 3. Mimari

- `desktop/` — Electron thin-client (`MertSwarm.exe`), Auto-Wake/Auto-Sleep mantığı
- `backend/` — FastAPI + 12-ajan motoru, RunPod üzerinde çalışır
- `frontend/` — React UI (vite build), FastAPI tarafından serve edilir
- `runpod/` — pod bootstrap/başlatma scriptleri
- `.github/workflows/` — CI (ruff+pytest) ve installer build (electron-builder → `.exe` artifact)

Detaylı kullanım kılavuzu için bkz. `SETUP.md`.

## 4. PR Kuralı — Asla Draft Açma

Bu depoda hiçbir ajan `draft` PR açmaz. Her PR doğrudan `draft=false` (incelemeye ve merge'e hazır) açılır. CI yeşil + ilgili onaylar (Yönetici 2 mimari onayı + Kalite Kontrol kanıtlı onayı) tamamlanan PR'lar sırayla (bağımlılık/merge sırasına uygun) hemen `main`'e merge edilir.
