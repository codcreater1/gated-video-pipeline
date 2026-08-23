"""Thumbnail testleri — OpenRouter'a hiç dokunmadan.

Üretecin enjekte edilebilir olması sayesinde asıl riskli kısımlar API çağrısı
yapmadan doğrulanabiliyor: prompt bölümün gerçek içeriğinden mi türüyor,
bütçe kapısı harcamadan önce mi karar veriyor, ve deftere tahmin değil
gerçek maliyet mi yazılıyor.
"""

from __future__ import annotations

import json

import pytest

from core import budget, config, db, thumbnail


@pytest.fixture(autouse=True)
def temp_dirs(tmp_path, monkeypatch):
    d = tmp_path / "thumbnails"
    d.mkdir()
    monkeypatch.setattr(config, "THUMBNAIL_DIR", d)


def _job(
    setting: str = "bambu korusu",
    companion: str = "utangaç porsuk",
    title: str = "Fen and the Quiet Grove",
) -> int:
    job_id = db.create_job("bedtime", "episode")
    db.update_job(
        job_id,
        title=title,
        duration_seconds=600,
        storyboard_json=json.dumps(
            {
                "premise": {
                    "protagonist": "Fen",
                    "setting": setting,
                    "character": companion,
                },
                "scenes": [],
            }
        ),
    )
    return job_id


class FakeGenerator:
    """Üretilen görseli ve gönderilen prompt'u saklar."""

    def __init__(self, image: bytes = b"\xff\xd8\xff" + b"x" * 400, cost: float = 0.037):
        self.image = image
        self.cost = cost
        self.calls: list[tuple[str, bytes | None]] = []

    def __call__(self, prompt: str, reference_png: bytes | None):
        self.calls.append((prompt, reference_png))
        return self.image, self.cost

    @property
    def prompt(self) -> str:
        assert self.calls, "üreteç hiç çağrılmadı"
        return self.calls[-1][0]


# --------------------------------------------------------------------------
# Prompt — thumbnail videoyu temsil etmek zorunda
# --------------------------------------------------------------------------

def test_prompt_bolumun_kendi_iceriginden_turuyor():
    """Genel bir prompt her bölümde aynı thumbnail'i üretir — varyasyon
    kapısının çözmeye çalıştığı sorunun thumbnail'deki hâli."""
    job_id = _job(setting="kar altında çam ormanı", companion="küçük baykuş")
    gen = FakeGenerator()

    thumbnail.generate(job_id, generator=gen)

    assert "kar altında çam ormanı" in gen.prompt
    assert "küçük baykuş" in gen.prompt
    assert "Fen" in gen.prompt


def test_prompt_referans_gorsele_sadik_kalmayi_istiyor():
    """Serbest üretim her bölümde başka bir su samuru çizerdi."""
    gen = FakeGenerator()
    thumbnail.generate(_job(), generator=gen)

    p = gen.prompt.lower()
    assert "reference image" in p
    assert "same otter" in p


def test_prompt_gorsel_dili_tasiyor():
    """content-guidelines §4: yuvarlak siluet, düşük kontrast, keskin köşe yok."""
    gen = FakeGenerator()
    thumbnail.generate(_job(), generator=gen)

    p = gen.prompt.lower()
    assert "rounded" in p
    assert "low contrast" in p
    assert "no text" in p


def test_prompt_yasakli_konulari_disliyor():
    """content-guidelines §3 — ikinci savunma hattı olarak prompt'ta."""
    gen = FakeGenerator()
    thumbnail.generate(_job(), generator=gen)

    p = gen.prompt.lower()
    for yasak in ("no people", "no brands", "no scary", "no clickbait"):
        assert yasak in p, yasak


# --------------------------------------------------------------------------
# Bütçe kapısı
# --------------------------------------------------------------------------

def test_gercek_maliyet_deftere_yazilir():
    """Tahmin değil, API'nin döndürdüğü `usage.cost`."""
    job_id = _job()
    gen = FakeGenerator(cost=0.041)

    result = thumbnail.generate(job_id, generator=gen)

    assert result.cost_usd == pytest.approx(0.041)
    assert db.job_spend(job_id) == pytest.approx(0.041)


def test_butce_dolu_ise_uretim_yapilmaz():
    """KRİTİK: kapı harcamadan ÖNCE karar vermeli, sonra değil."""
    job_id = _job()
    budget.commit(job_id, "llm", config.BUDGET_MAX_USD_PER_VIDEO, "test")

    gen = FakeGenerator()
    with pytest.raises(thumbnail.ThumbnailError, match="BÜTÇE"):
        thumbnail.generate(job_id, generator=gen)

    assert not gen.calls, "bütçe dolu ama API çağrılmış"


def test_ucretsiz_yanit_deftere_sifir_yazar():
    job_id = _job()
    thumbnail.generate(job_id, generator=FakeGenerator(cost=0.0))
    assert db.job_spend(job_id) == pytest.approx(0.0)


# --------------------------------------------------------------------------
# Dosya
# --------------------------------------------------------------------------

def test_gorsel_diske_yazilir():
    job_id = _job()
    result = thumbnail.generate(job_id, generator=FakeGenerator())

    assert result.path.exists()
    assert result.path == thumbnail.path_for(job_id)
    assert result.path.read_bytes().startswith(b"\xff\xd8\xff")


def test_youtube_boyut_tavani_asilirsa_reddedilir():
    """YouTube thumbnail tavanı 2 MB; aşan dosya yüklemede reddedilirdi."""
    kocaman = b"\xff\xd8\xff" + b"x" * (config.THUMBNAIL_MAX_BYTES + 1)

    with pytest.raises(thumbnail.ThumbnailError, match="tavanı"):
        thumbnail.generate(_job(), generator=FakeGenerator(image=kocaman))


def test_bos_gorsel_reddedilir():
    with pytest.raises(thumbnail.ThumbnailError):
        thumbnail.generate(_job(), generator=FakeGenerator(image=b""))


# --------------------------------------------------------------------------
# Zarif düşüş
# --------------------------------------------------------------------------

def test_anahtar_yoksa_ensure_none_doner(monkeypatch):
    """Thumbnail eksikliği videoyu üretilmemiş saymaya yetmez."""
    monkeypatch.setattr(config, "OPENROUTER_API_KEY", "")
    assert thumbnail.ensure(_job()) is None


def test_uretec_patlarsa_ensure_none_doner():
    def broken(prompt, reference_png):
        raise thumbnail.ThumbnailError("OpenRouter 503")

    assert thumbnail.ensure(_job(), generator=broken) is None


def test_bilinmeyen_is_none_doner():
    assert thumbnail.ensure(999_999, generator=FakeGenerator()) is None


def test_configured_anahtara_bakiyor(monkeypatch):
    monkeypatch.setattr(config, "OPENROUTER_API_KEY", "")
    assert not thumbnail.configured()
    monkeypatch.setattr(config, "OPENROUTER_API_KEY", "sk-or-test")
    assert thumbnail.configured()


# --------------------------------------------------------------------------
# Onay kartı
# --------------------------------------------------------------------------

def test_onay_karti_thumbnaili_gosteriyor(tmp_path, monkeypatch):
    """İnsan onaylarken thumbnail'i görmeli — yanıltıcı thumbnail videonun
    kendisi kadar politika riski taşıyor."""
    from core import approval

    for name in ("PENDING_DIR", "APPROVED_DIR", "REJECTED_DIR"):
        d = tmp_path / name.lower()
        d.mkdir()
        monkeypatch.setattr(config, name, d)

    job_id = _job()
    thumbnail.generate(job_id, generator=FakeGenerator())

    card = approval.submit(job_id)

    assert card.thumbnail_path
    assert card.to_dict()["thumbnail_path"].endswith(f"job_{job_id}.jpg")


def test_thumbnail_yoksa_kart_bos_alanla_gelir(tmp_path, monkeypatch):
    from core import approval

    for name in ("PENDING_DIR", "APPROVED_DIR", "REJECTED_DIR"):
        d = tmp_path / name.lower()
        d.mkdir()
        monkeypatch.setattr(config, name, d)

    card = approval.submit(_job())

    assert card.thumbnail_path == ""
