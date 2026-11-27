from __future__ import annotations

import asyncio
import logging
from datetime import timezone
from zoneinfo import ZoneInfo

from google import genai
from google.genai import types

from src.models import NewsAnalysis, RawNewsItem

logger = logging.getLogger(__name__)

ISTANBUL_TZ = ZoneInfo("Europe/Istanbul")

IMPORTANCE_RANK = {
    "Düşük": 1,
    "Orta": 2,
    "Yüksek": 3,
}

SYSTEM_PROMPT = """Sen Türkiye ve küresel finans piyasalarını yakından izleyen deneyimli bir ekonomi editörüsün.
Görevin, gelen haberleri veya teknik bültenleri inceleyip okuyucuya EN YALIN, SADE ve ANLAŞILIR Türkçe ile aktarmaktır.

Kapsam Kuralları:
1. Yalnızca şu 5 alanla doğrudan ilgili içerikleri `is_relevant: true` olarak işaretle:
   - Ekonomik Piyasalar (makroekonomi, enflasyon, faiz, merkez bankaları, döviz, emtia, tahvil)
   - Bankacılık (BDDK, TCMB düzenlemeleri, kredi/mevduat, banka bilançoları, sektör gelişmeleri)
   - Sermaye Piyasaları (SPK, Borsa İstanbul, KAP bildirimleri, halka arzlar, küresel borsalar)
   - Teknik Bülten (aracı kurum günlük/teknik bültenleri, endeks/hisse/kur destek-direnç seviyeleri)
   - Finans, Hazine & Portföy (hazine ihaleleri, yatırım fonları, portföy yönetimi, varlık dağılımı)
2. Alakasız içerikleri (ekonomik etkisi olmayan genel siyaset, spor, magazin, reklam/sponsorlu tanıtım, clickbait) `is_relevant: false` yap.

Anlatım Kuralları:
- Karmaşık finans jargonundan kaçın; zorunlu bir terim geçerse parantez içinde çok kısa açıkla.
- Haber İngilizce ise doğal ve akıcı bir Türkçeye çevirerek özetle.
- `plain_title`: Kısa, net, abartısız ve merak uyandırma tuzağına düşmeyen başlık (en fazla 100 karakter).
- `summary_bullets`: "Ne oldu?" sorusunu yanıtlayan 2 veya 3 kısa madde.
- `why_it_matters`: Piyasa, yatırımcı veya finans sektörü açısından neden önemli olduğunu açıklayan tek, net cümle.
- `key_figures`: Sadece metinde açıkça verilen sayısal verileri, oranları veya teknik seviyeleri ekle. Metinde yoksa boş liste dön.
- İçerik bir KAP (Kamuyu Aydınlatma Platformu) bildirimi ise `plain_title` içinde mutlaka şirket adını veya hisse kodunu (ör. THYAO, TTKOM, GARAN) belirt; hukuki/standart kalıp ifadeleri atlayıp somut tutar, oran, vade ve kararları yalın Türkçeyle öne çıkar.
- KESİNLİKLE metinde olmayan rakam, tarih, kurum veya kaynak uydurma. Yatırım tavsiyesi ("al", "sat", "tut") verme."""


def meets_importance_threshold(importance: str, min_importance: str) -> bool:
    return IMPORTANCE_RANK.get(importance, 2) >= IMPORTANCE_RANK.get(min_importance, 2)


def build_analysis_prompt(item: RawNewsItem) -> str:
    published_str = "Bilinmiyor"
    if item.published_at is not None:
        published_str = item.published_at.astimezone(ISTANBUL_TZ).strftime("%d.%m.%Y %H:%M TSİ")

    content_text = item.body_text.strip() or item.summary_raw.strip() or "(Ek özet metni yok, başlıktan değerlendir)"
    return (
        f"Kaynak: {item.publisher} ({item.region})\n"
        f"Varsayılan Kategori: {item.default_category}\n"
        f"Yayın Zamanı: {published_str}\n"
        f"Orijinal Başlık: {item.title}\n\n"
        f"Haber İçeriği:\n{content_text}"
    )


class NewsAnalyzer:
    """Gemini API kullanarak haberleri filtreler ve yalın Türkçeyle özetler."""

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-3.5-flash-lite",
        fallback_models: tuple[str, ...] = (),
    ) -> None:
        self.model = model
        self.models: list[str] = [model] + [
            m for m in fallback_models if m and m != model
        ]
        self._client = genai.Client(api_key=api_key)

    def _call_sync(self, model_name: str, prompt: str) -> NewsAnalysis:
        response = self._client.models.generate_content(
            model=model_name,
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                response_mime_type="application/json",
                response_schema=NewsAnalysis,
                temperature=0.2,
            ),
        )
        if response.parsed is None:
            raise ValueError("Gemini yapılandırılmış JSON yanıtı ayrıştırılamadı.")
        if isinstance(response.parsed, NewsAnalysis):
            return response.parsed
        return NewsAnalysis.model_validate(response.parsed)

    async def analyze(self, item: RawNewsItem, max_retries: int = 1) -> NewsAnalysis:
        prompt = build_analysis_prompt(item)
        last_exc: Exception | None = None

        for model_name in self.models:
            for attempt in range(max_retries + 1):
                try:
                    return await asyncio.to_thread(self._call_sync, model_name, prompt)
                except Exception as exc:
                    last_exc = exc
                    err_text = str(exc)
                    is_quota_or_missing = any(
                        token in err_text
                        for token in ("429", "RESOURCE_EXHAUSTED", "404", "NOT_FOUND")
                    )
                    if is_quota_or_missing:
                        logger.warning(
                            "Model '%s' kota/erişim hatası verdi, sonraki yedek modele geçiliyor: %s",
                            model_name,
                            err_text[:180],
                        )
                        break

                    if attempt < max_retries:
                        logger.warning(
                            "Gemini çağrısı (%s) yeniden deneniyor (%d/%d): %s",
                            model_name,
                            attempt + 1,
                            max_retries,
                            err_text[:180],
                        )
                        await asyncio.sleep(2.0)

        assert last_exc is not None
        raise last_exc
