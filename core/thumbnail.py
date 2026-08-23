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

# Referans kare kirpma penceresi (oran). SceneView karakterleri taban
# cizgisine (BASELINE_PCT=72) oturtuyor ve yatayda ortaya yakin yerlestiriyor;
# bu pencere o bandi 16:9 koruyarak sikistiriyor.
CROP_W, CROP_H = 0.62, 0.62
CROP_X, CROP_Y = 0.19, 0.24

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


# Format API'nin SOYLEDIGI degil, baytlarin KENDISI. Canli cagrida
# `output_format: "jpeg"` istenmesine ragmen PNG dondu; dosyayi .jpg olarak
# kaydedip YouTube'a image/jpeg diye yuklemek thumbnail'i reddettirirdi.
# YouTube thumbnails.set JPEG, PNG, GIF ve BMP kabul ediyor, o yuzden
# donusturmeye gerek yok — dogru adi ve dogru mimetype'i vermek yeterli.
_SIGNATURES: tuple[tuple[bytes, str, str], ...] = (
    (b"\xff\xd8\xff", "jpg", "image/jpeg"),
    (b"\x89PNG\r\n\x1a\n", "png", "image/png"),
    (b"GIF8", "gif", "image/gif"),
    (b"BM", "bmp", "image/bmp"),
)


def detect_format(data: bytes) -> tuple[str, str]:
    """(uzanti, mimetype). Taninmayan bicim ThumbnailError."""
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        # WebP'yi YouTube kabul etmiyor; erken ve net soyle.
        raise ThumbnailError(
            "Model WebP dondurdu; YouTube thumbnail'de WebP kabul etmiyor."
        )
    for signature, ext, mime in _SIGNATURES:
        if data.startswith(signature):
            return ext, mime
    raise ThumbnailError(f"Taninmayan gorsel bicimi: {data[:8]!r}")


@dataclass
class ThumbnailResult:
    job_id: int
    path: Path
    cost_usd: float
    model: str
    prompt: str
    mimetype: str = "image/jpeg"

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

    # Kare GONDERILMEDEN once kirpiliyor.
    #
    # Referans-gudumlu uretim referansin duzenini koruyor: model "yakinlas"
    # talimatini kismen uyguluyor ve genis plana demirli kaliyor. Iki canli
    # denemede de karakterler thumbnail icin kucuk kaldi.
    #
    # Modelle guresmek yerine kaynagi kirpiyoruz — o zaman "duzeni koru"
    # egilimi aleyhimize degil lehimize calisiyor. Nereyi kirpacagimizi
    # tahmin etmek gerekmiyor: SceneView karakterleri sabit konuma koyuyor
    # (backgrounds/layout.ts BASELINE_PCT=72), yani kadrajdaki yerleri belli.
    crop = f"crop=iw*{CROP_W}:ih*{CROP_H}:iw*{CROP_X}:ih*{CROP_Y}"

    proc = subprocess.run(
        [
            exe, "-hide_banner", "-loglevel", "error",
            "-ss", str(max(0.0, at_seconds)),
            "-i", str(video_path),
            "-frames:v", "1",
            "-vf", crop,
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

    # Kompozisyon talimati ONCE geliyor. Ilk surumde tarif once, kompozisyon
    # sonra yazilmisti ve model referansi oldugu gibi tekrarladi: karakterler
    # thumbnail icin fazla kucuk kaldi. YouTube akisinda kare ~320px genisligine
    # inildigi icin "biraz daha buyuk" yetmiyor, olcu vermek gerekiyor.
    return (
        f"Close-up YouTube thumbnail. Crop in tight on the characters: "
        f"{subject} should fill about half the frame height, placed left of "
        f"centre, with the companion beside them slightly smaller. "
        f"This is viewed at 320 pixels wide, so the characters must read "
        f"instantly — do not reproduce a wide establishing shot. "
        f"Setting: a {setting}, kept simple and pushed to the background. "
        f"Keep the exact character designs, colours and art style from the "
        f"reference image — same otter, same companion, same palette. "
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
        # `input_references` duz dize DEGIL, nesne dizisi bekliyor. Dokumantasyon
        # "base64 data URLs" dediginden once dize gonderilmisti ve API 400 ile
        # reddetti (ZodError: expected object, received string).
        data_url = "data:image/png;base64," + base64.b64encode(reference_png).decode()
        body["input_references"] = [
            {"type": "image_url", "image_url": {"url": data_url}}
        ]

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

def path_for(job_id: int, ext: str = "jpg") -> Path:
    return config.THUMBNAIL_DIR / f"job_{job_id}.{ext}"


def find(job_id: int) -> Path | None:
    """Uretilmis thumbnail'i uzantisindan bagimsiz bulur.

    Model hangi bicimi dondurduyse dosya o adla duruyor; cagiranlar uzanti
    tahmin etmemeli.
    """
    if not config.THUMBNAIL_DIR.exists():
        return None
    for candidate in sorted(config.THUMBNAIL_DIR.glob(f"job_{job_id}.*")):
        return candidate
    return None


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

    ext, mimetype = detect_format(image)

    config.THUMBNAIL_DIR.mkdir(parents=True, exist_ok=True)
    # Onceki denemeden baska uzantili bir dosya kalmis olabilir.
    if (stale := find(job_id)) is not None:
        stale.unlink()
    target = path_for(job_id, ext)
    target.write_bytes(image)

    # Gerçekleşen maliyet deftere: tahmin değil, API'nin söylediği.
    budget.commit(job_id, SPEND_CATEGORY, cost, detail=config.THUMBNAIL_MODEL)

    return ThumbnailResult(
        job_id=job_id,
        path=target,
        cost_usd=cost,
        model=config.THUMBNAIL_MODEL,
        prompt=prompt,
        mimetype=mimetype,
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
