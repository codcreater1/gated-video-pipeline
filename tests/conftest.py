"""Testler gerçek veri kökünü ve gerçek API'leri ASLA kullanmaz."""

from __future__ import annotations

from pathlib import Path

import pytest

from core import config, db


@pytest.fixture(autouse=True)
def temp_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """DB yolunu geçici dizine yönlendirir ve şemayı kurar."""
    db_dir = tmp_path / "db"
    db_dir.mkdir()
    monkeypatch.setattr(config, "DB_DIR", db_dir)
    monkeypatch.setattr(config, "DB_PATH", db_dir / "test.sqlite3")
    db.init()
    return db_dir


@pytest.fixture(autouse=True)
def no_paid_apis(monkeypatch: pytest.MonkeyPatch):
    """Test paketi ASLA para harcamaz.

    Bu koruma bir olaydan sonra eklendi: `.env`'e OPENROUTER_API_KEY yazilinca
    `pipeline.run()` icindeki `thumbnail.ensure()` gercek API cagrilari yapmaya
    basladi ve tam test kosusu 50 saniyeden 287 saniyeye cikti — her hat
    calistiran test bir thumbnail satin aliyordu.

    Anahtarlari testin basinda bosaltmak, "sahte uretec gecmeyi unuttum"
    hatasini sessiz bir faturaya degil, net bir hataya cevirir.
    """
    for name in ("OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "KLING_API_KEY"):
        monkeypatch.setattr(config, name, "", raising=False)
        monkeypatch.delenv(name, raising=False)
