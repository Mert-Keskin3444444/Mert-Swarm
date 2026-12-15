#!/usr/bin/env bash
# Mert Swarm servislerini durdur
echo "Swarm durduruluyor..."
[ -f /tmp/swarm_backend.pid ] && kill "$(cat /tmp/swarm_backend.pid)" 2>/dev/null && echo "  Backend durduruldu"
# /tmp/swarm_vllm.pid artık tek bir vLLM sürecinin değil, baslat.sh'teki
# vllm_supervisor crash-loop döngüsünün PID'ini tutuyor (bkz. baslat.sh #4).
# O döngüyü öldürmek sadece bir sonraki yeniden deneme girişimini engeller —
# GPU'yu tutan gerçek `vllm.entrypoints.openai.api_server` süreci (ve onu
# başlatan start_vllm_a40.sh ara kabuğu) ayrı bir alt süreçtir ve ayrıca
# durdurulmalıdır, bu yüzden komut satırına göre de (`pkill -f`) temizleniyor.
[ -f /tmp/swarm_vllm.pid ] && kill "$(cat /tmp/swarm_vllm.pid)" 2>/dev/null && echo "  vLLM supervisor durduruldu"
pkill -f "vllm.entrypoints.openai.api_server" 2>/dev/null && echo "  vLLM sunucu süreci durduruldu"
pkill -f "runpod/start_vllm_a40.sh" 2>/dev/null
rm -f /tmp/swarm_backend.pid /tmp/swarm_vllm.pid
echo "Tamamlandı."
