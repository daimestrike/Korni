from __future__ import annotations

from typing import List, Optional
from pydantic import BaseModel, Field


class PersonEntry(BaseModel):
    surname: str = Field(
        default="",
        description="Основная фамилия (или фамилия после брака / обвиняемого). На языке оригинала или в современной русской орфографии.",
    )
    alt_surname: str = Field(
        default="",
        description="Девичья фамилия (до брака), альтернативное написание или сомнительный вариант (например, 'Бас / Басс').",
    )
    given_name: str = Field(default="", description="Имя.")
    patronymic: str = Field(default="", description="Отчество (если есть).")
    role: str = Field(
        default="",
        description="Роль в документе: жених, невеста, обвиняемый, свидетель, родитель, умерший, следователь, упомянутый и т.д.",
    )
    birth_or_age: str = Field(
        default="",
        description="Год рождения, дата рождения или возраст (например: '1885 г.р.' или '24 года').",
    )
    nationality: str = Field(default="", description="Национальность, если указана.")
    origin_or_address: str = Field(
        default="",
        description="Откуда родом или адрес проживания (село, город, улица, район, область).",
    )
    occupation_or_notes: str = Field(
        default="",
        description="Профессия, место работы, звание, родственные связи или важные детали.",
    )


class PageAnalysis(BaseModel):
    page_number: int = Field(description="Номер страницы PDF (с жёлтой метки p.N на изображении или переданный в запросе).")
    doc_type: str = Field(
        default="other",
        description=(
            "Тип документа на странице: marriage_record (брак), birth_record (рождение), "
            "death_record (смерть), nkvd_case (следственное дело/допрос/приговор), "
            "metric_book (метрическая книга), list_or_census (список/перепись), "
            "certificate (справка/удостоверение), letter (письмо), cover_or_index (обложка/опись), "
            "blank (пустая/нечитаемая), other."
        ),
    )
    date_text: str = Field(default="", description="Дата документа или события (как на странице, например '18.02.1937').")
    year: Optional[int] = Field(default=None, description="Год события/документа (4 цифры), если удалось определить.")
    act_or_case_number: str = Field(default="", description="Номер акта ЗАГС, следственного дела, ордера или архивный шифр.")
    archive_ref: str = Field(default="", description="Архивный шифр (фонд, опись, дело, лист), если виден на странице.")
    places: List[str] = Field(
        default_factory=list,
        description="Все географические названия, населённые пункты, районы, области, улицы и учреждения на странице (откуда).",
    )
    people: List[PersonEntry] = Field(
        default_factory=list,
        description="Все упомянутые на странице люди (кто).",
    )
    summary: str = Field(
        default="",
        description="Краткое описание сути документа на странице (1-2 предложения на русском: что произошло, кто и откуда).",
    )
    confidence: str = Field(
        default="medium",
        description="Уверенность распознавания почерка: high, medium или low.",
    )


class BatchPageAnalysis(BaseModel):
    pages: List[PageAnalysis] = Field(
        default_factory=list,
        description="Список разобранных страниц в порядке их номеров.",
    )
