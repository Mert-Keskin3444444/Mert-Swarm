"""backend/runtime/vllm_manager.py — model-switch süreç yönetimi testleri.

Gerçek subprocess/pkill/disk çağrısı yok (sandbox) — her şey mock'lanır.
"""
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.runtime import vllm_manager


def test_model_dir_for_matches_start_vllm_a40_sh_convention():
    # runpod/start_vllm_a40.sh: MODEL_DIR="/workspace/llm/$(basename $MODEL)"
    assert vllm_manager.model_dir_for("Qwen/Qwen2.5-Coder-32B-Instruct-AWQ") == (
        vllm_manager.MODEL_LLM_DIR / "Qwen2.5-Coder-32B-Instruct-AWQ"
    )


def test_is_downloaded_checks_config_json(tmp_path, monkeypatch):
    monkeypatch.setattr(vllm_manager, "MODEL_LLM_DIR", tmp_path)
    assert vllm_manager.is_downloaded("org/some-model") is False
    model_dir = tmp_path / "some-model"
    model_dir.mkdir()
    (model_dir / "config.json").write_text("{}")
    assert vllm_manager.is_downloaded("org/some-model") is True


def test_write_env_overrides_updates_existing_and_appends_new(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text("MERT_SWARM_API_KEY=abc\nLLM_MODEL=old-model\n")
    monkeypatch.setattr(vllm_manager, "ENV_FILE", env_file)
    vllm_manager._write_env_overrides({"LLM_MODEL": "new-model", "VLLM_QUANTIZATION": "awq_marlin"})
    content = env_file.read_text()
    assert "MERT_SWARM_API_KEY=abc" in content
    assert "LLM_MODEL=new-model" in content
    assert "LLM_MODEL=old-model" not in content
    assert "VLLM_QUANTIZATION=awq_marlin" in content


def test_kill_existing_vllm_kills_pidfile_and_pkills(tmp_path, monkeypatch):
    pid_file = tmp_path / "swarm_vllm.pid"
    pid_file.write_text("4242")
    monkeypatch.setattr(vllm_manager, "VLLM_PID_FILE", pid_file)
    with patch.object(vllm_manager.os, "kill") as mock_kill, \
         patch.object(vllm_manager.subprocess, "run") as mock_run:
        vllm_manager._kill_existing_vllm()
    mock_kill.assert_called_once()
    assert mock_kill.call_args[0][0] == 4242
    assert not pid_file.exists()
    patterns = [c.args[0][-1] for c in mock_run.call_args_list]
    assert "vllm.entrypoints.openai.api_server" in patterns
    assert "runpod/start_vllm_a40.sh" in patterns


@pytest.mark.asyncio
async def test_switch_model_kills_old_writes_env_and_launches_new(tmp_path, monkeypatch):
    workspace = tmp_path / "mert-swarm"
    (workspace / "runpod").mkdir(parents=True)
    (workspace / "runpod" / "start_vllm_a40.sh").write_text("#!/bin/bash\n")
    monkeypatch.setattr(vllm_manager, "WORKSPACE", workspace)
    monkeypatch.setattr(vllm_manager, "ENV_FILE", workspace / ".env")
    monkeypatch.setattr(vllm_manager, "VLLM_LOG", workspace / ".swarm_runtime" / "vllm_switch.log")
    monkeypatch.setattr(vllm_manager, "VLLM_PID_FILE", tmp_path / "swarm_vllm.pid")

    mock_proc = MagicMock()
    mock_proc.pid = 5150
    mock_create = AsyncMock(return_value=mock_proc)

    with patch.object(vllm_manager, "_kill_existing_vllm") as mock_kill, \
         patch.object(vllm_manager.asyncio, "create_subprocess_exec", mock_create):
        await vllm_manager.switch_model(
            "QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ", "awq_marlin", "qwen3_coder"
        )

    mock_kill.assert_called_once()
    env_content = (workspace / ".env").read_text()
    assert "LLM_MODEL=QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ" in env_content
    assert "VLLM_QUANTIZATION=awq_marlin" in env_content
    assert "VLLM_TOOL_CALL_PARSER=qwen3_coder" in env_content
    assert vllm_manager.VLLM_PID_FILE.read_text() == "5150"
    call_env = mock_create.call_args.kwargs["env"]
    assert call_env["LLM_MODEL"] == "QuantTrio/Qwen3-Coder-30B-A3B-Instruct-AWQ"


@pytest.mark.asyncio
async def test_switch_model_clears_stale_overrides_when_new_model_has_none(tmp_path, monkeypatch):
    """Önceki modelin VLLM_QUANTIZATION/VLLM_TOOL_CALL_PARSER/VLLM_MAX_* değerleri
    .env'de kalıp quantization=None olan bir sonraki modele sızmamalı (bkz.
    backend/config/models.json'daki quantization=null "future" modeller)."""
    workspace = tmp_path / "mert-swarm"
    (workspace / "runpod").mkdir(parents=True)
    (workspace / "runpod" / "start_vllm_a40.sh").write_text("#!/bin/bash\n")
    monkeypatch.setattr(vllm_manager, "WORKSPACE", workspace)
    env_file = workspace / ".env"
    env_file.write_text(
        "LLM_MODEL=old-model\nVLLM_QUANTIZATION=awq_marlin\n"
        "VLLM_TOOL_CALL_PARSER=qwen3_coder\nVLLM_MAX_MODEL_LEN=32768\nVLLM_MAX_SEQS=16\n"
    )
    monkeypatch.setattr(vllm_manager, "ENV_FILE", env_file)
    monkeypatch.setattr(vllm_manager, "VLLM_LOG", workspace / ".swarm_runtime" / "vllm_switch.log")
    monkeypatch.setattr(vllm_manager, "VLLM_PID_FILE", tmp_path / "swarm_vllm.pid")

    mock_proc = MagicMock()
    mock_proc.pid = 123
    mock_create = AsyncMock(return_value=mock_proc)

    with patch.object(vllm_manager, "_kill_existing_vllm"), \
         patch.object(vllm_manager.asyncio, "create_subprocess_exec", mock_create):
        await vllm_manager.switch_model("Qwen/Qwen4-35B-A3B", None, None)

    env_content = env_file.read_text()
    assert "LLM_MODEL=Qwen/Qwen4-35B-A3B" in env_content
    assert "VLLM_QUANTIZATION=awq_marlin" not in env_content
    assert "VLLM_TOOL_CALL_PARSER=qwen3_coder" not in env_content
    assert "VLLM_QUANTIZATION=\n" in env_content
    assert "VLLM_TOOL_CALL_PARSER=\n" in env_content
    assert "VLLM_MAX_MODEL_LEN=\n" in env_content
    assert "VLLM_MAX_SEQS=\n" in env_content
