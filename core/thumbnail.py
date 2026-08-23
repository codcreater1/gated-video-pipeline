"""Thumbnail üretimi — OpenRouter üzerinden nano-banana.

Bu, hattaki tek görüntü modeli kullanımı ve neden bir istisna olduğu önemli.

`docs/content-guidelines.md §4` bölüm görsellerini kod-tabanlı vektöre
bağlıyor: aynı bileşen her bölümde aynı karakteri üretsin diye, tutarlılık
**inşaen** garanti olsun diye. Thumbnail o kuralın kapsamında değil — video
içeriği değil, pazarlama yüzeyi. Video başına bir kare, tek seferlik, ve
Made for Kids bir kanalda tıklanma oranı retention'dan sonraki en önemli
kaldıraç (§1: MFK kanalda kapanan gelir yollarını düşün).

**Serbest üretim yapılmıyor.** Modele bölümün GERÇEK render karesi
`input_references` olarak veriliyor. Sebebi iki katmanlı:

1. Serbest üretim her bölümde başka bir su samuru çizerdi. Fen'in sabit
   olması markanın tek sürekliliği (`ideation.PROTAGONIST`); thumbnail'de
   başka bir hayvan göstermek onu bitirirdi.
2. Videoyu temsil etmeyen thumbnail, YouTube'un yanıltıcı thumbnail
   politikasına girer. Çocuk kanalında bu, denenecek bir şey değil.

Bütçe: OpenRouter fiyatı token bazlı, bu yüzden kapı muhafazakâr bir ön
tahminle karar veriyor (`config.THUMBNAIL_ESTIMATE_USD`), deftere ise
API'nin döndürdüğü gerçek `usage.cost` yazılıyor.

Anahtar yoksa adım sessizce atlanır ve hat çalışmaya devam eder — KLING_API_KEY
ile aynı davranış. Thumbnail'siz video yayınlanabilir; YouTube kendi karesini
seçer.
"""

from __future__ import annotations

import base64
import json
import shutil
import subprocess
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from core import budget, config, db

SPEND_CATEGORY = "thumbnail"

# Kanal A'nın görsel dili — content-guidelines §4'ten. Prompt'a bunlar
# giriyor ki thumbnail videodan kopuk görünmesin.
VISUAL_LANGUAGE = (
    "soft rounded shapes with no sharp corners, low saturation, low contrast, "
    "calm night palette, moonlight, flat vector illustration style, "
    "no text, no letters, no watermark, no logo"
)

# Yasaklı konular — content-guidelines §3. Modele NE İSTEMEDİĞİMİZİ söylemek,
# istemediğimiz şeyin kazara çıkmasına karşı ikinci savunma.
NEGATIVE = (
    "no people, no human faces, no brands, no products, no scary elements, "
    "no danger, no weapons, no food emphasis, no clickbait arrows or circles"
)


class ThumbnailError(Exception):
    """Thumbnail üretilemedi. Hattı durdurmaz."""


@dataclass
class ThumbnailResult:
    job_id: int
    path: Path
    cost_usd: float
    model: str
    prompt: str

    @property
    def size_kb(self) -> int:
        return self.path.stat().st_size // 1024


class Generator(Protocol):
    """Görsel üreteci. Testlerde sahte bir üreteçle değiştirilebilir —
    böylece prompt ve bütçe mantığı API'ye dokunmadan doğrulanır."""

    def __call__(self, prompt: str, reference_png: bytes | None) -> tuple[bytes, float]:
        """(görsel baytları, gerçekleşen maliyet USD) döner."""
        ...


# --------------------------------------------------------------------------
# Referans kare
# --------------------------------------------------------------------------

def extract_reference_frame(video_path: Path, at_seconds: float = 0.0) -> bytes | None:
    """Videodan tek kare çıkarır — thumbnail'in referansı bu.

    ffmpeg yoksa None döner: referanssız üretim yapmaktansa thumbnail'siz
    kalmak yeğdir (modül docstring'indeki iki sebep).
    """
    exe = shutil.which("ffmpeg")
    if not exe or not video_path.exists():
        return None

    proc = subprocess.run(
        [
            exe, "-hide_banner", "-loglevel", "error",
            "-ss", str(max(0.0, at_seconds)),
            "-i", str(video_path),
            "-frames:v", "1",
            "-f", "image2pipe", "-vcodec", "png", "-",
        ],
        capture_output=True,
        timeout=120,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout:
        return None
    return proc.stdout


# --------------------------------------------------------------------------
# Prompt
# --------------------------------------------------------------------------

def build_prompt(job: dict[str, Any]) -> str:
    """Bölümün KENDİ içeriğinden prompt üretir.

    Premise'ten türetiliyor çünkü thumbnail videoyu temsil etmek zorunda.
    Genel bir "sevimli hayvan" prompt'u hem her bölümde aynı şeyi üretir
    (varyasyon kapısının çözmeye çalıştığı sorun) hem de içerikle bağı kopar.
    """
    board = json.loads(job.get("storyboard_json") or "{}")
    premise = board.get("premise", {})

    setting = premise.get("setting") or "quiet forest at night"
    companion = premise.get("character") or ""
    protagonist = premise.get("protagonist") or "Fen"

    subject = f"{protagonist} the otter"
    if companion:
        subject += f" together with a {companion}"

    return (
        f"A YouTube thumbnail for a calm children's bedtime story. "
        f"{subject}, in a {setting}. "
        f"Keep the exact character designs, colours and art style from the "
        f"reference image — same otter, same companion, same palette. "
        f"Recompose them into a clear, uncluttered thumbnail: subjects larger "
        f"and centred, generous empty space, readable at small size. "
        f"Style: {VISUAL_LANGUAGE}. Avoid: {NEGATIVE}."
    )


# --------------------------------------------------------------------------
# OpenRouter
# --------------------------------------------------------------------------

def configured() -> bool:
    return bool(config.OPENROUTER_API_KEY)


def _openrouter_generate(prompt: str, reference_png: bytes | None) -> tuple[bytes, float]:
    """OpenRouter /api/v1/images çağrısı.

    Yanıt biçimi: data[].b64_json + data[].media_type, usage.cost.
    """
    if not configured():
        raise ThumbnailError(
            "OPENROUTER_API_KEY tanımlı değil. .env'e ekle veya thumbnail "
            "adımını atla — hat thumbnail'siz de çalışır."
        )

    body: dict[str, Any] = {
        "model": config.THUMBNAIL_MODEL,
        "prompt": prompt,
        "n": 1,
        "aspect_ratio": "16:9",
        "output_format": "jpeg",
    }
    if reference_png:
        data_url = "data:image/png;base64," + base64.b64encode(reference_png).decode()
        body["input_references"] = [data_url]

    request = urllib.request.Request(
        config.OPENROUTER_IMAGES_URL,
        data=json.dumps(body).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {config.OPENROUTER_API_KEY}",
            "Content-Type": "application/json",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            payload = json.loads(response.read())
    except urllib.error.HTTPError as exc:
        # Gövde anahtarı içerebilir; yalnızca durum kodunu ve kısa metni sızdır.
        detail = exc.read()[:300].decode("utf-8", "replace") if exc.fp else ""
        raise ThumbnailError(f"OpenRouter {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise ThumbnailError(f"OpenRouter'a ulaşılamadı: {exc.reason}") from exc

    items = payload.get("data") or []
    if not items or not items[0].get("b64_json"):
        raise ThumbnailError(f"Yanıtta görsel yok: {str(payload)[:200]}")

    image = base64.b64decode(items[0]["b64_json"])
    cost = float((payload.get("usage") or {}).get("cost") or 0.0)
    return image, cost


# --------------------------------------------------------------------------
# Üretim
# --------------------------------------------------------------------------

def path_for(job_id: int) -> Path:
    return config.THUMBNAIL_DIR / f"job_{job_id}.jpg"


def generate(job_id: int, generator: Generator | None = None) -> ThumbnailResult:
    """İş için thumbnail üretir ve diske yazar.

    Onaydan ÖNCE çağrılır: insan inceleme kartında thumbnail'i görmeli.
    Yayın anında üretmek, hiç kimsenin bakmadığı bir thumbnail demek olurdu —
    ve yanıltıcı thumbnail, videonun kendisi kadar politika riski taşıyor.
    """
    job = db.get_job(job_id)
    if job is None:
        raise ValueError(f"İş bulunamadı: {job_id}")

    gen = generator or _openrouter_generate
    if generator is None and not configured():
        raise ThumbnailError(
            "OPENROUTER_API_KEY tanımlı değil — thumbnail adımı atlandı."
        )

    # ⛔ BÜTÇE KAPISI — harcamadan önce. Gerçek maliyet API'den gelecek ama
    # kapı ondan önce karar vermek zorunda.
    decision = budget.check(job_id, config.THUMBNAIL_ESTIMATE_USD)
    if not decision.allowed:
        raise ThumbnailError(f"BÜTÇE: {decision.reason}")

    reference = extract_reference_frame(
        Path(job.get("output_path") or ""),
        at_seconds=_reference_offset(job),
    )
    prompt = build_prompt(job)

    image, cost = gen(prompt, reference)
    if not image:
        raise ThumbnailError("Üretici boş görsel döndürdü.")

    if len(image) > config.THUMBNAIL_MAX_BYTES:
        raise ThumbnailError(
            f"Thumbnail {len(image) // 1024} KB — YouTube tavanı "
            f"{config.THUMBNAIL_MAX_BYTES // 1024} KB."
        )

    config.THUMBNAIL_DIR.mkdir(parents=True, exist_ok=True)
    target = path_for(job_id)
    target.write_bytes(image)

    # Gerçekleşen maliyet deftere: tahmin değil, API'nin söylediği.
    budget.commit(job_id, SPEND_CATEGORY, cost, detail=config.THUMBNAIL_MODEL)

    return ThumbnailResult(
        job_id=job_id,
        path=target,
        cost_usd=cost,
        model=config.THUMBNAIL_MODEL,
        prompt=prompt,
    )


def _reference_offset(job: dict[str, Any]) -> float:
    """Referans kareyi videonun ortasından al.

    Başı ve sonu kasıtlı olarak sakin: bölüm açılışta yerleşiyor, sonda
    karanlığa iniyor (content-guidelines §4). Ortası sahnenin en dolu hâli.
    """
    duration = float(job.get("duration_seconds") or 0)
    return duration / 2 if duration else 5.0


def ensure(job_id: int, generator: Generator | None = None) -> ThumbnailResult | None:
    """Thumbnail üretmeyi dener; olmazsa None döner.

    Hattın çağırdığı budur: thumbnail eksikliği bir videoyu üretilmemiş
    saymaya yetmez. YouTube kendi karesini seçer ve video yayınlanır.
    """
    try:
        return generate(job_id, generator=generator)
    except (ThumbnailError, ValueError):
        return None
