from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

CategoryType = Literal[
    "Ekonomik Piyasalar",
    "Bankacılık",
    "Sermaye Piyasaları",
    "Teknik Bülten",
    "Finans, Hazine & Portföy",
]

ImportanceType = Literal["Yüksek", "Orta", "Düşük"]


@dataclass(frozen=True)
class SourceConfig:
    """YAML üzerinden yüklenen tek bir haber kaynağı tanımı."""

    id: str
    name: str
    region: str
    default_category: str
    url: str
    type: str = "rss"
    enabled: bool = True


@dataclass
class RawNewsItem:
    """Kaynaktan toplanan, henüz özetlenmemiş ham haber öğesi."""

    uid: str
    title_hash: str
    title: str
    url: str
    source_id: str
    source_name: str
    publisher: str
    region: str
    default_category: str
    summary_raw: str = ""
    body_text: str = ""
    published_at: datetime | None = None
    extra: dict[str, str] = field(default_factory=dict)


class NewsAnalysis(BaseModel):
    """Gemini yapılandırılmış çıktı şeması."""

    is_relevant: bool = Field(
        description=(
            "Haber ekonomi, finansal piyasalar, bankacılık, sermaye piyasaları, "
            "teknik bülten, hazine, yatırım veya portföy yönetimi ile doğrudan ilgiliyse true; "
            "aksi halde (spor, magazin, reklam, alakasız siyaset vb.) false."
        )
    )
    category: CategoryType = Field(
        description="Haberin en uygun ana kategorisi."
    )
    importance: ImportanceType = Field(
        description=(
            "Piyasa/sektör etkisi: Merkez bankası kararları, kritik makro veriler, "
            "BDDK/SPK düzenlemeleri ve büyük piyasa hareketleri için 'Yüksek'; "
            "olağan sektör/şirket/bülten haberleri için 'Orta'; ikincil/küçük haberler için 'Düşük'."
        )
    )
    plain_title: str = Field(
        description="En fazla 100 karakterlik, herkesin anlayacağı sade Türkçe haber başlığı."
    )
    summary_bullets: list[str] = Field(
        min_length=1,
        max_length=3,
        description=(
            "Haberi karmaşık jargondan arındırarak anlatan 2 veya 3 kısa, yalın Türkçe madde."
        ),
    )
    why_it_matters: str = Field(
        description="Piyasa, yatırımcı veya bankacılık/finans sektörü açısından etkisini anlatan tek cümle."
    )
    key_figures: list[str] = Field(
        default_factory=list,
        description=(
            "Yalnızca haber metninde açıkça geçen önemli rakam, oran veya teknik seviyeler "
            "(ör. 'Politika faizi: %50'). Metinde yoksa boş liste dön."
        ),
    )
