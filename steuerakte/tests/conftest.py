"""Gilt für alle Tests: Fehler aus Tests gehören nicht in den echten Fehlerbericht."""

import pytest

from steuerakte import bericht


@pytest.fixture(autouse=True)
def eigener_bericht(tmp_path, monkeypatch):
    monkeypatch.setattr(bericht, "DATEI", tmp_path / "Fehlerbericht.txt")
