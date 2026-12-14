# Mert Swarm Desktop

12 ajanlı otonom AI kodlama asistanı. Tüm işlem RunPod A40'ta çalışır; PC'ne sadece ince istemci `MertSwarm.exe` yüklenir.

## Mimari

```
PC (MertSwarm.exe)  ──WebSocket──▶  RunPod A40
  Electron kabuğu                   ├── FastAPI backend (port 7779)
  loadURL(runpodUrl)                 ├── React UI (statik, aynı sunucudan)
  Config: %APPDATA%\MertSwarm\      ├── 12 ajan motoru
                                     ├── vLLM — Qwen2.5-Coder-32B-AWQ
                                     └── SQLite görev tahtası
```

## RunPod Başlatma

```bash
bash /workspace/mert-swarm/runpod/baslat.sh
```

İlk çalıştırmada repo klonlanır, Python ortamı kurulur, UI build alınır, vLLM ve backend başlar.
Pod silinip yenisi açılsa bile sadece bu komut yeterli.

## MertSwarm.exe Kullanımı

1. `release/MertSwarm.exe` dosyasını çalıştır.
2. RunPod proxy URL'ini gir: `https://<POD_ID>-7779.proxy.runpod.net`
3. Bağlan — URL kaydedilir, bir daha sormaz.
4. RunPod her güncellenince exe'de değişiklik gerekmez.

## Geliştirme

```bash
# Backend testleri
pip install -r backend/requirements.txt
pytest tests/backend/ -v

# UI geliştirme (RunPod üzerinde)
cd frontend && npm ci && npm run dev

# Exe derleme (Windows'ta)
cd desktop && npm ci && npm run build
```

## Ekip Yapısı

| Rol | Model | Görev |
|-----|-------|-------|
| Koordinatör | Sonnet | Pod start/stop, görev dağıtımı |
| Genel Müdür | Sonnet | Karar/risk denetimi |
| Y1, Y2 | Sonnet | Hız, darboğaz, karar kalitesi |
| H1–H4 | **Opus** | Kod yazan tek ekip, izole worktree |
| KK | Sonnet | Acımasız kalite denetimi |
| PR Merge | Sonnet | CI yeşil + KK onayı → merge |
| Hata Ayıklayıcı | Sonnet | Kök neden analizi |
| Araştırmacı | Sonnet | Teknik araştırma |
