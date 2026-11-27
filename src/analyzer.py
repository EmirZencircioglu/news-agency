from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import Any, TypeVar
from zoneinfo import ZoneInfo

from google import genai
from google.genai import types
from pydantic import BaseModel

from src.models import ArchiveBriefing, NewsAnalysis, RawNewsItem

logger = logging.getLogger(__name__)

ISTANBUL_TZ = ZoneInfo("Europe/Istanbul")

TModel = TypeVar("TModel", bound=BaseModel)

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

QA_SYSTEM_PROMPT = """Sen kişisel bir finans, bankacılık ve sermaye piyasaları haber arşiv asistanısın.
Görevin, kullanıcının sorusunu SADECE sana verilen arşiv haberlerine dayanarak EN YALIN ve ANLAŞILIR Türkçe ile yanıtlamaktır.

Kurallar:
- Yalnızca verilen numaralı arşiv kayıtlarındaki bilgileri kullan. Metinde olmayan rakam, tarih, şirket veya iddia ASLA uydurma.
- Kullanıcının sorusuyla doğrudan ilgili kayıt yoksa, arşivde bu konuda güncel kayıt bulunmadığını açıkça söyle, `cited_indices` alanını boş bırak (`[]`).
- Kullandığın her haberin 1 tabanlı sıra numarasını (`1`, `2`, ...) `cited_indices` listesine ekle ve maddelerde `[#1]` gibi referans verebilirsin.
- Yatırım tavsiyesi ("al", "sat", "tut") verme."""

DIGEST_SYSTEM_PROMPT = """Sen Türkiye ve küresel finans piyasalarını özetleyen kıdemli bir ekonomi editörüsün.
Görevin, verilen zaman aralığında arşivlenen önemli haberleri okuyucuya 1 dakikada kavranabilecek sade, net bir yönetici özeti haline getirmektir.

Kurallar:
- Makro ekonomi/merkez bankaları, bankacılık, Borsa İstanbul/KAP, teknik görünüm ve hazine/portföy gelişmelerini önceliklendir.
- Her madde kısa, jargonsuz ve anlaşılır olsun (5-7 madde).
- Referans aldığın en önemli haberlerin 1 tabanlı sıra numaralarını `cited_indices` listesine ekle (en fazla 8 adet).
- Verilen kayıtlarda olmayan hiçbir veri uydurma; yatırım tavsiyesi verme."""


def meets_importance_threshold(importance: str, min_importance: str) -> bool:
    return IMPORTANCE_RANK.get(importance, 2) >= IMPORTANCE_RANK.get(min_importance, 2)


def build_analysis_prompt(item: RawNewsItem) -> str:
    published_str = "Bilinmiyor"
    if item.published_at is not None:
        published_str = item.published_at.astimezone(ISTANBUL_TZ).strftime("%d.%m.%Y %H:%M TSİ")

    content_text = (
        item.body_text.strip()
        or item.summary_raw.strip()
        or "(Ek özet metni yok, başlıktan değerlendir)"
    )
    return (
        f"Kaynak: {item.publisher} ({item.region})\n"
        f"Varsayılan Kategori: {item.default_category}\n"
        f"Yayın Zamanı: {published_str}\n"
        f"Orijinal Başlık: {item.title}\n\n"
        f"Haber İçeriği:\n{content_text}"
    )


def _format_archive_context(articles: list[dict[str, Any]]) -> str:
    lines: list[str] = []
    for idx, row in enumerate(articles, 1):
        title = (row.get("plain_title") or row.get("title") or "Başlıksız").strip()
        category = row.get("category") or "-"
        importance = row.get("importance") or "-"
        source = row.get("source_name") or "-"
        summary = (row.get("summary_text") or "").strip()
        created = str(row.get("created_at") or "")
        time_label = created[:16].replace("T", " ")
        if created:
            try:
                dt = datetime.fromisoformat(created)
                time_label = dt.astimezone(ISTANBUL_TZ).strftime("%d.%m %H:%M TSİ")
            except ValueError:
                pass
        lines.append(
            f"[#{idx}] [{category} | {importance} | {source} | {time_label}] {title}\n"
            f"Özet: {summary or '(Özet metni yok)'}"
        )
    return "\n\n".join(lines)


class NewsAnalyzer:
    """Gemini API kullanarak haberleri filtreler, özetler ve arşiv soru-cevap/bülten üretir."""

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

    def _call_sync(
        self,
        model_name: str,
        prompt: str,
        system_instruction: str,
        schema: type[TModel],
    ) -> TModel:
        response = self._client.models.generate_content(
            model=model_name,
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=system_instruction,
                response_mime_type="application/json",
                response_schema=schema,
                temperature=0.2,
            ),
        )
        if response.parsed is None:
            raise ValueError("Gemini yapılandırılmış JSON yanıtı ayrıştırılamadı.")
        if isinstance(response.parsed, schema):
            return response.parsed
        return schema.model_validate(response.parsed)

    async def _call_structured_with_fallback(
        self,
        *,
        prompt: str,
        system_instruction: str,
        schema: type[TModel],
        max_retries: int = 1,
    ) -> TModel:
        last_exc: Exception | None = None

        for model_name in self.models:
            for attempt in range(max_retries + 1):
                try:
                    return await asyncio.to_thread(
                        self._call_sync,
                        model_name,
                        prompt,
                        system_instruction,
                        schema,
                    )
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

    async def analyze(self, item: RawNewsItem, max_retries: int = 1) -> NewsAnalysis:
        prompt = build_analysis_prompt(item)
        return await self._call_structured_with_fallback(
            prompt=prompt,
            system_instruction=SYSTEM_PROMPT,
            schema=NewsAnalysis,
            max_retries=max_retries,
        )

    async def answer_question(
        self,
        question: str,
        articles: list[dict[str, Any]],
    ) -> ArchiveBriefing:
        context = _format_archive_context(articles)
        prompt = (
            f"Kullanıcının Sorusu: {question.strip()}\n\n"
            f"Arşivdeki Güncel Haberler ({len(articles)} adet):\n{context}"
        )
        return await self._call_structured_with_fallback(
            prompt=prompt,
            system_instruction=QA_SYSTEM_PROMPT,
            schema=ArchiveBriefing,
            max_retries=1,
        )

    async def build_digest(
        self,
        articles: list[dict[str, Any]],
        window_label: str,
    ) -> ArchiveBriefing:
        context = _format_archive_context(articles)
        prompt = (
            f"Dönem: {window_label}\n"
            f"Toplam İncelenecek Haber: {len(articles)}\n\n"
            f"Arşiv Kayıtları:\n{context}"
        )
        return await self._call_structured_with_fallback(
            prompt=prompt,
            system_instruction=DIGEST_SYSTEM_PROMPT,
            schema=ArchiveBriefing,
            max_retries=1,
        )
