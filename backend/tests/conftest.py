"""Fixture comuni: password dell'API impostata e rate limit azzerato a ogni test."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from api.sicurezza import azzera_limiti

PASSWORD_TEST = "password-di-prova"
HEADER_OK = {"Authorization": f"Bearer {PASSWORD_TEST}"}


@pytest.fixture(autouse=True)
def _sicurezza_api(monkeypatch):
    monkeypatch.setenv("PASSWORD_APP", PASSWORD_TEST)
    azzera_limiti()
    yield
    azzera_limiti()
