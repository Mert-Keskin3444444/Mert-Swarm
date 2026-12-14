#!/usr/bin/env bash
# Mert Swarm servislerini durdur
echo "Swarm durduruluyor..."
[ -f /tmp/swarm_backend.pid ] && kill "$(cat /tmp/swarm_backend.pid)" 2>/dev/null && echo "  Backend durduruldu"
[ -f /tmp/swarm_vllm.pid ]    && kill "$(cat /tmp/swarm_vllm.pid)"    2>/dev/null && echo "  vLLM durduruldu"
rm -f /tmp/swarm_backend.pid /tmp/swarm_vllm.pid
echo "Tamamlandı."
