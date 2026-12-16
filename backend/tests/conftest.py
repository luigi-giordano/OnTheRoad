"""Fixture comuni: password dell'API impostata e rate limit azzerato a ogni test."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from api.sicurezza import azzera_limiti
from config import CONFIG

PASSWORD_TEST = "password-di-prova"
HEADER_OK = {"Authorization": f"Bearer {PASSWORD_TEST}"}
PASSWORD_ADMIN_TEST = "password-operatore-di-prova"
HEADER_ADMIN = {"Authorization": f"Bearer {PASSWORD_ADMIN_TEST}"}


@pytest.fixture(autouse=True)
def _sicurezza_api(monkeypatch, tmp_path):
    monkeypatch.setenv("PASSWORD_APP", PASSWORD_TEST)
    monkeypatch.setenv("PASSWORD_ADMIN", PASSWORD_ADMIN_TEST)
    # nessun test può toccare il vero .mcp-token/
    monkeypatch.setitem(CONFIG, "mcp_token_dir", tmp_path / "mcp-token")
    azzera_limiti()
    yield
    azzera_limiti()
