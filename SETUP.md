# Mert Swarm Desktop — Kurulum ve Kullanım Kılavuzu

## 1. Proje Nedir

Mert Swarm Desktop, 12 ajanlı otonom bir kodlama asistanı sistemidir. Birden fazla uzman ajan (planlayıcı, kodlayıcı, test yazarı, güvenlik denetçisi vb.) birlikte çalışarak yazılım görevlerini uçtan uca tamamlar.

Sistem **thin-client** mimarisiyle çalışır: bilgisayarınızda yalnızca ince bir Windows masaüstü kabuğu (`MertSwarm.exe`) bulunur. Tüm ağır hesaplama — GPU, dil modeli (LLM), 12 ajanın çalıştırılması, veritabanı, dosya sistemi ve arayüz — uzaktaki RunPod sunucusunda gerçekleşir.

## 2. Mimari

```
┌─────────────────────┐        ┌──────────────────────────────┐
│   Windows PC         │        │   RunPod (A40 GPU, 48GB)      │
│                       │        │                                │
│  MertSwarm.exe        │  HTTP/ │  /workspace/mert-swarm         │
│  (Electron kabuk)     │  WS    │  ├─ vLLM (Qwen2.5-Coder-32B)   │
│  — sadece pencere   ──┼───────▶│  ├─ 12 Ajan Motoru (FastAPI)   │
│    ve bağlantı        │        │  ├─ React Arayüzü (statik)     │
│                       │        │  └─ SQLite veritabanı          │
└───────────────────────┘        └──────────────────────────────┘
```

- PC'nizin CPU/GPU/diski **kullanılmaz**.
- RunPod tarafı güncellendiğinde `.exe` otomatik en güncel arayüzü yükler (ekstra kurulum gerekmez).
- Kalıcı veri `esp5gmxb9r` adlı network volume'da (600 GB) saklanır; pod silinse bile veri kaybolmaz.

## 3. İlk Kurulum

1. `MertSwarm.exe` dosyasını ilk kez çalıştırın.
2. Açılan ayar ekranında iki bilgi girilir:
   - **RunPod API Key**: [runpod.io](https://runpod.io) hesabınızın **Settings → API Keys** bölümünden alınır.
   - **Proxy URL**: Pod'unuzun adresi, şu formatta: `https://<POD_ID>-7779.proxy.runpod.net` (POD_ID, RunPod konsolunda "My Pods" sayfasında pod'un ID'sidir).
3. Bilgiler `%APPDATA%\MertSwarm\config.json` dosyasına kaydedilir; bir daha sorulmaz (değiştirmek isterseniz ayarlar menüsünden erişilebilir).
4. Kaydettikten sonra uygulama otomatik olarak pod'u başlatıp arayüze bağlanır.

## 4. Auto-Wake / Auto-Sleep Nasıl Çalışır

**Açılışta (Auto-Wake):**
- `MertSwarm.exe` açıldığı an RunPod API'sine bağlanır.
- Pod kapalıysa (EXITED) otomatik başlatır.
- "Host'ta yeterli GPU yok" hatası alınırsa, eski pod silinip aynı kalıcı volume ile yeni bir A40 pod açılır.
- Şık bir yükleme ekranı üç adımı gösterir: **Pod açılıyor → vLLM + 12 Ajan hazırlanıyor → Bağlandı!**
- Backend `/health` endpoint'i 200 dönünce otomatik olarak ana 3 sütunlu arayüze geçilir.

**Kapanışta (Auto-Sleep):**
- `.exe` kapatıldığında (`before-quit`), RunPod API'sine `podStop` isteği gönderilir — pod durur ($0/saat).
- İsteğe bağlı "Arka planda açık bırak" seçeneği de mevcuttur (varsayılan: kapatınca durdur).

**Çift Güvenlik:**
- Elektrik kesintisi veya `.exe` çökmesi ihtimaline karşı, backend tarafında **30 dakikalık boşta kalma (idle) zamanlayıcısı** da bağımsız olarak çalışır ve pod'u otomatik durdurur (`backend/auto_sleep.py`).

## 5. Pod Yönetimi (RunPod Konsolu)

1. [runpod.io/console/pods](https://runpod.io/console/pods) adresine gidip giriş yapın.
2. **"Mert Engine Ai"** adlı pod'u bulun.
3. Buradan manuel olarak:
   - **Start/Stop**: Pod'u elle başlatıp durdurabilirsiniz.
   - **Loglar**: Container loglarını görüntüleyip hata ayıklayabilirsiniz.
   - **Terminate**: Pod'u tamamen silebilirsiniz (volume etkilenmez, veriler kalır).
4. Volume (`esp5gmxb9r`) RunPod konsolunda **Storage** sekmesinden ayrı olarak yönetilir; pod silinse de volume kalıcıdır.

## 6. Sorun Giderme (Troubleshooting)

| Belirti | Açıklama | Çözüm |
|---|---|---|
| Tarayıcıda "Waiting for service to respond" | Pod açıldı ama içindeki başlatma betiği (`baslat.sh`) hâlâ çalışıyor (git clone, pip/npm kurulumu, vLLM yükleme) | Birkaç dakika bekleyin; sayfa otomatik yenilenir |
| `HTTP ERROR 404` proxy sayfasında | Script henüz 7779 portunda bir servis açmadı | Aynı şekilde bekleyin; script ilerledikçe port açılır |
| Pod "Exit code 127" ile duruyor | Genellikle script içinde bulunamayan bir komut (örn. `git`, `node`) veya private repo'ya clone sırasında kimlik doğrulama hatası | Pod loglarına bakın; repo private ise clone URL'ine erişim token'ı (`GITHUB_TOKEN`) eklenmeli |
| "There are not enough free GPUs on the host machine" | Pod'un bağlı olduğu fiziksel host'ta GPU doluluğu var | Pod'u terminate edip aynı volume (`esp5gmxb9r`) ile yeniden oluşturun — RunPod otomatik farklı/müsait bir host seçer |
| vLLM kurulumu çok yavaş ilerliyor | Network volume'un disk I/O hızı sınırlı (~8MB/s gözlemlenebilir); `pip install vllm` büyük CUDA bağımlılıkları indirip yazdığı için zaman alır | Normal bir durumdur; ilk kurulumda 5-15 dakika sürebilir, sabırla bekleyin |
| Model klasörü var ama boş kalmış, model inmiyor | Script yalnızca klasörün var olup olmadığını kontrol ediyorsa (içeriğini değil), yarım kalmış bir indirmeden sonra klasörü "tamam" sanıp atlayabilir | Script içindeki kontrolün klasör varlığı yerine içindeki `config.json` dosyasının varlığına bakması gerekir; boş klasörü silip script'i yeniden çalıştırın |

## 7. Geliştirici Notları

**Repo Yapısı:**
```
Mert-Swarm/
├─ backend/        # FastAPI + 12 ajan motoru (Python)
├─ desktop/        # Electron thin-client (MertSwarm.exe kaynağı)
├─ frontend/       # React arayüzü (build edilip backend tarafından servis edilir)
├─ runpod/         # Pod başlatma betikleri (baslat.sh, start_vllm_a40.sh)
└─ tests/          # pytest testleri (backend)
```

**CI/CD (GitHub Actions):**
- `lint-and-test` (Ubuntu, Python 3.11): `ruff check` + `pytest` çalıştırır.
- `desktop-build` (Windows, Node 20): `npm install` + `build:check` ile Electron tarafını doğrular.
- Her push'ta otomatik tetiklenir; her iki job da yeşil olmadan değişiklik güvenilir sayılmaz.

**MertSwarm.exe auto-update (private repo proxy):**
Repo private olduğundan `electron-updater`'ın runtime güncelleme kontrolü
GitHub'ın `github` sağlayıcısıyla doğrudan çalışmaz (auth'suz 404). RunPod
pod'unda `GITHUB_RELEASE_TOKEN` ortam değişkenine salt-okunur (`Contents: read`
yetkili) bir GitHub PAT koyun — `backend/api/desktop_update.py` bu token ile
`GET /api/desktop/latest/{dosya}` üzerinden en son release asset'ini (
`latest.yml`, `.exe`, `.blockmap`) proxy'ler; `main.js` `autoUpdater`'ı bu
endpoint'e `generic` sağlayıcıyla yönlendirir. Token hiçbir zaman `.exe`'ye
gömülmez.

**Yerel geliştirme:**
```powershell
# Backend testleri
cd backend
pytest

# Lint
ruff check .

# Desktop build kontrolü
cd desktop
npm install
npm run build:check
```
