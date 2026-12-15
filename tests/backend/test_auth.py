"""backend/api/auth.py — paylaşılan fail-closed API anahtarı kontrolü."""
import pytest
from fastapi import HTTPException

from backend.api import auth as auth_module


def test_check_api_key_rejects_everything_when_unset(monkeypatch):
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", "")
    with pytest.raises(HTTPException) as exc:
        auth_module.check_api_key(None)
    assert exc.value.status_code == 503
    with pytest.raises(HTTPException):
        auth_module.check_api_key("herhangi-bir-değer")


def test_check_api_key_rejects_wrong_key_when_set(monkeypatch):
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", "gizli-anahtar")
    with pytest.raises(HTTPException) as exc:
        auth_module.check_api_key("yanlış")
    assert exc.value.status_code == 401
    with pytest.raises(HTTPException):
        auth_module.check_api_key(None)


def test_check_api_key_accepts_correct_key_when_set(monkeypatch):
    monkeypatch.setattr(auth_module, "MERT_SWARM_API_KEY", "gizli-anahtar")
    auth_module.check_api_key("gizli-anahtar")  # exception atmamalı
