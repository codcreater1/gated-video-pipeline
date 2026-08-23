"""Otomasyon sözleşmesi — n8n'in dallandığı yüzey.

n8n `otomasyon run` çağırır ve iki şeye bakar: çıkış kodu ve `--json` çıktısı.
İkisi de sessizce değişebilecek türden şeyler; değişirlerse workflow yanlış
dallanır ve bunu kimse fark etmez çünkü hat yine "çalışıyor" görünür.

En kritik ayrım: **kapı durdurması arıza değildir.** Varyasyon kapısı bir
videoyu reddettiğinde veya günlük tavan dolduğunda hat doğru çalışmıştır.
Bunu arızayla aynı çıkış koduna koymak, tavanın dolduğu her akşam alarm
üretirdi — ve bir süre sonra alarmlar kapatılır, sonra gerçek arıza kaçırılır.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from test_pipeline import fake_generator, fake_narrator, fake_renderer
from typer.testing import CliRunner

from core import cli, config, db, pipeline


@pytest.fixture(autouse=True)
def temp_output(tmp_path, monkeypatch):
    for name in ("PENDING_DIR", "APPROVED_DIR", "REJECTED_DIR"):
        d = tmp_path / name.lower()
        d.mkdir()
        monkeypatch.setattr(config, name, d)


def _run(**kw):
    kw.setdefault("generator", fake_generator())
    kw.setdefault("narrator", fake_narrator())
    kw.setdefault("renderer", fake_renderer)
    return pipeline.run(**kw)


def _fill_daily_cap():
    today = datetime.now(UTC).isoformat()
    for _ in range(config.HARD_DAILY_CAP_LONGFORM):
        j = db.create_job("bedtime", "episode")
        db.update_job(j, status=db.JobStatus.PUBLISHED.value, published_at=today)


# --------------------------------------------------------------------------
# Çıkış kodları — sözleşmenin kendisi
# --------------------------------------------------------------------------

def test_cikis_kodlari_birbirinden_ayri():
    """Üçü de farklı olmalı; ikisi çakışırsa n8n dalları birleşir."""
    kodlar = [pipeline.EXIT_PRODUCED, pipeline.EXIT_HALTED, pipeline.EXIT_FAILED]
    assert len(set(kodlar)) == 3


def test_basarili_uretim_sifir_doner():
    assert pipeline.exit_code(_run()) == pipeline.EXIT_PRODUCED
    assert pipeline.outcome(_run()) == "produced"


def test_kapi_durdurmasi_arizadan_ayri_kod_doner():
    """KRİTİK: kapı çalıştı = hat doğru çalıştı. Alarm üretilmemeli."""
    _fill_daily_cap()
    results = _run()

    assert pipeline.outcome(results) == "halted"
    assert pipeline.exit_code(results) == pipeline.EXIT_HALTED
    assert pipeline.exit_code(results) != pipeline.EXIT_FAILED


def test_gercek_ariza_failed_doner():
    def broken(job_id):
        raise RuntimeError("Remotion çöktü")

    results = _run(renderer=broken)

    assert pipeline.outcome(results) == "failed"
    assert pipeline.exit_code(results) == pipeline.EXIT_FAILED


# --------------------------------------------------------------------------
# Hangi duruş hangi sınıfa giriyor
# --------------------------------------------------------------------------

def test_varyasyon_reddi_kapi_sayilir():
    sabit = "The same story told the exact same way every single time. " * 40
    gen = fake_generator(text=sabit)

    from test_pipeline import _publish

    _publish(_run(generator=gen))
    results = _run(generator=gen)

    varyasyon = next(r for r in results if r.stage == "varyasyon")
    assert not varyasyon.ok
    assert varyasyon.halted, "varyasyon reddi arıza olarak sınıflanmış"
    assert pipeline.outcome(results) == "halted"


def test_butce_asimi_kapi_sayilir():
    from core import budget

    def broke(job_id, premise, fmt):
        raise budget.BudgetExceeded("Aylık tavan aşıldı.")

    results = _run(generator=broke)

    senaryo = next(r for r in results if r.stage == "senaryo")
    assert senaryo.halted
    assert pipeline.outcome(results) == "halted"


def test_seslendirme_hatasi_ariza_sayilir():
    """Kokoro çökmesi kapı değil; insan bakmalı."""

    def broken(job_id, storyboard, channel):
        raise RuntimeError("Kokoro modeli yok")

    results = _run(narrator=broken)

    stage = next(r for r in results if r.stage == "seslendirme")
    assert not stage.halted
    assert pipeline.outcome(results) == "failed"


def test_pasif_kanal_kapi_sayilir():
    results = _run(channel=config.Channel.STORYTIME)
    assert pipeline.outcome(results) == "halted"


# --------------------------------------------------------------------------
# JSON biçimi
# --------------------------------------------------------------------------

REQUIRED_KEYS = {"outcome", "ok", "job_id", "stopped_at", "reason", "stages"}


def test_rapor_sozlesme_alanlarini_tasir():
    report = pipeline.report(_run())

    assert REQUIRED_KEYS <= set(report)
    assert report["outcome"] == "produced"
    assert report["ok"] is True
    assert report["stopped_at"] is None
    assert report["job_id"] > 0


def test_rapor_durduran_asamayi_isaretler():
    _fill_daily_cap()
    report = pipeline.report(_run())

    assert report["stopped_at"] == "kadans"
    assert report["ok"] is False
    assert "tavan" in report["reason"]


def test_rapor_asamalari_sirayla_tasir():
    report = pipeline.report(_run())
    stages = [s["stage"] for s in report["stages"]]

    assert stages == [
        "kadans", "senaryo", "seslendirme", "varyasyon", "render", "thumbnail", "onay",
    ]
    assert all({"stage", "ok", "halted", "detail"} <= set(s) for s in report["stages"])


def test_rapor_json_serilestirilebilir():
    """n8n stdout'u JSON.parse ediyor; serileşmeyen alan hattı sessizce kırar."""
    payload = json.dumps(pipeline.report(_run()), ensure_ascii=False)
    assert json.loads(payload)["outcome"] == "produced"


# --------------------------------------------------------------------------
# CLI ucu
# --------------------------------------------------------------------------

runner = CliRunner()


def test_cli_json_ciktisi_ve_kodu_uyumlu(monkeypatch):
    # Sonuç ÖNCE hesaplanır: _run() içeride pipeline.run çağırıyor ve onu
    # yamalamak özyineleme üretir.
    results = _run()
    monkeypatch.setattr(pipeline, "run", lambda **kw: results)

    result = runner.invoke(cli.app, ["run", "--json"])

    assert result.exit_code == pipeline.EXIT_PRODUCED
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert payload["outcome"] == "produced"


def test_cli_kapi_durdurmasinda_10_doner(monkeypatch):
    _fill_daily_cap()
    results = _run()
    monkeypatch.setattr(pipeline, "run", lambda **kw: results)

    result = runner.invoke(cli.app, ["run", "--json"])

    assert result.exit_code == pipeline.EXIT_HALTED
    assert json.loads(result.stdout.strip().splitlines()[-1])["outcome"] == "halted"


def test_cli_beklenmeyen_cokme_de_json_uretir(monkeypatch):
    """Hat import anında bile çökse n8n ayrıştırabilir bir şey görmeli."""

    def boom(**kw):
        raise RuntimeError("veri diski yok")

    monkeypatch.setattr(pipeline, "run", boom)

    result = runner.invoke(cli.app, ["run", "--json"])

    assert result.exit_code == pipeline.EXIT_FAILED
    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert payload["outcome"] == "failed"
    assert "veri diski yok" in payload["reason"]


def test_cli_bilinmeyen_kanal_ariza_kodu_doner():
    result = runner.invoke(cli.app, ["run", "--channel", "yok"])
    assert result.exit_code == pipeline.EXIT_FAILED


# --------------------------------------------------------------------------
# n8n workflow'lari — sozlesmenin diger ucu
# --------------------------------------------------------------------------
# Workflow'lar CLI'ı isimle çağırır. Bir komut yeniden adlandırılırsa JSON
# sessizce yanlış kalır: n8n hâlâ çalışır, komut her gece başarısız olur ve
# bunu kimse fark etmez. Aşağıdakiler o boşluğu kapatır.

WORKFLOW_DIR = Path(config.REPO_ROOT) / "workflows"


def _workflows() -> list[dict]:
    files = sorted(WORKFLOW_DIR.glob("*.json"))
    assert files, "workflows/ boş — n8n export'ları kayıp"
    return [json.loads(f.read_text(encoding="utf-8")) for f in files]


def _command_nodes(wf: dict) -> list[dict]:
    return [n for n in wf["nodes"] if n["type"].endswith("executeCommand")]


def test_workflow_json_gecerli():
    assert len(_workflows()) >= 3


def test_workflowlarin_cagirdigi_komutlar_var():
    """Yeniden adlandırılan bir komut, workflow'u sessizce kırardı."""
    known = {c.name or c.callback.__name__ for c in cli.app.registered_commands}
    # typer komut adlarında alt çizgi yerine tire kullanır
    known |= {n.replace("_", "-") for n in known}

    for wf in _workflows():
        for node in _command_nodes(wf):
            cmd = node["parameters"]["command"]
            # "={{ $env.OTOMASYON_BIN }} run --json ..." → "run"
            after_bin = cmd.split("}}", 1)[-1].strip()
            subcommand = after_bin.split()[0]
            assert subcommand in known, (
                f"{wf['name']} → '{subcommand}' diye bir komut yok. "
                f"Mevcut: {sorted(known)}"
            )


def test_komut_dugumleri_kapi_durdurmasinda_akisi_kesmiyor():
    """KRİTİK: `otomasyon run` kapı durdurmasında 10 döner.

    n8n'in varsayılan davranışı sıfır olmayan çıkış kodunda workflow'u hata
    sayıp durdurmak. O hâlde günlük tavanın dolduğu her akşam workflow
    "başarısız" görünürdü — kapı doğru çalışırken.
    """
    for wf in _workflows():
        for node in _command_nodes(wf):
            assert node.get("onError") == "continueRegularOutput", (
                f"{wf['name']} / {node['name']}: onError ayarlı değil, "
                f"kapı durdurması arıza gibi görünür"
            )


def test_workflowlar_kapali_geliyor():
    """Repo'dan gelen workflow kendiliğinden üretim yapmaya başlamamalı."""
    for wf in _workflows():
        assert wf.get("active") is False, f"{wf['name']} açık geliyor"


def test_uretim_workflowu_uc_sonucu_da_ayiriyor():
    """produced / halted / failed — üçü ayrı dala gitmeli."""
    uretim = next(w for w in _workflows() if "run --json" in json.dumps(w))
    switch = next(n for n in uretim["nodes"] if n["type"].endswith("switch"))
    keys = {r["outputKey"] for r in switch["parameters"]["rules"]["values"]}

    assert keys == {"produced", "halted", "failed"}
