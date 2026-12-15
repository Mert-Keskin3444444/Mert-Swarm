# Mert Swarm Desktop — Proje Kuralları

Bu depoda çalışan her ajan/oturum (lokal veya bulut) aşağıdaki kuralları uygulamak zorundadır.

## 1. Yerel PC Kullanılmaz

Kullanıcının fiziksel bilgisayarında hiçbir kurulum/build/test yapılmaz. Tüm kod GitHub üzerinden, tüm çalıştırma RunPod pod veya GitHub Actions/cloud session üzerinden yürütülür. Geçici işlem gerekiyorsa sistem temp dizini kullanılır, kullanıcının görünür klasörlerine (Desktop vb.) hiçbir şey yazılmaz.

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
