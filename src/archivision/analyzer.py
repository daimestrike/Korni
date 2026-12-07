from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

from .models import BatchPageAnalysis, PageAnalysis

INTERACTIONS_REST_URL = "https://generativelanguage.googleapis.com/v1/interactions"

SYSTEM_PROMPT = """Ты — опытный архивист-палеограф, специалист по дореволюционным и советским документам XIX–XX веков (русский, украинский, польский, немецкий рукописный и машинописный текст).

На вход подаётся изображение одной архивной страницы или контакт-лист с несколькими страницами, где каждая ячейка помечена жёлтой меткой `p.<номер>` (например `p.215`).

Твоя задача — для КАЖДОЙ страницы из списка определить:
1. **ЧТО** это за документ (`doc_type`, дата `date_text`, год `year`, номер акта/дела `act_or_case_number`, архивный шифр `archive_ref`, краткая суть `summary`).
2. **КТО** упомянут на странице (`people`): аккуратно расшифруй ВСЕ фамилии, имена, отчества (включая девичьи / до брака в `alt_surname`), роли (жених, невеста, обвиняемый, свидетель, родитель, умерший, следователь и т.д.), возраст/год рождения, национальность, профессию/примечания.
   - Если почерк неоднозначен (например, «Бас» или «Басс», «Баш» или «Бас»), укажи наиболее вероятный вариант в `surname` и второй вариант в `alt_surname`, а `confidence` поставь `medium` или `low`.
   - Никогда не выдумывай фамилии и даты — если не читается, так и отметь.
3. **ОТКУДА** (`places` и `origin_or_address`): все упомянутые города, сёла, колонии, районы, области/губернии, улицы, предприятия и учреждения.

Если страница — обложка, опись, справка о прошивке или пустой лист, всё равно верни запись для неё с `doc_type` = `cover_or_index` или `blank` и пустым списком `people` (если людей нет).
Верни строго JSON по заданной схеме, ровно по одному объекту в `pages` на каждый запрошенный номер страницы."""


def _extract_output_text(resp_json: Dict[str, Any]) -> str:
    """Extract concatenated text from trailing model_output steps of an Interaction REST response."""
    steps = resp_json.get("steps") or []
    chunks: List[str] = []
    for step in reversed(steps):
        if step.get("type") != "model_output":
            if chunks:
                break
            continue
        step_texts: List[str] = []
        for part in step.get("content") or []:
            if part.get("type") == "text" and part.get("text"):
                step_texts.append(part["text"])
        if step_texts:
            chunks.insert(0, "".join(step_texts))
    return "".join(chunks)


class GeminiArchiveAnalyzer:
    def __init__(self, api_key: str, model: str = "gemini-4-hydrogen") -> None:
        if not api_key:
            raise ValueError(
                "Не задан API-ключ Gemini. Укажите переменную окружения GEMINI_API_KEY "
                "или выполните: ./archivist config --api-key ВАШ_КЛЮЧ"
            )
        self.api_key = api_key
        self.model = model
        self._schema = BatchPageAnalysis.model_json_schema()
        self._sdk_client = None
        try:
            from google import genai  # type: ignore

            client = genai.Client(api_key=api_key)
            if hasattr(client, "interactions"):
                self._sdk_client = client
        except Exception:
            self._sdk_client = None

    def _call_interactions_api(self, prompt: str, image_b64: str) -> str:
        input_payload = [
            {"type": "text", "text": prompt},
            {
                "type": "image",
                "data": image_b64,
                "mime_type": "image/jpeg",
            },
        ]
        response_format = {
            "type": "text",
            "mime_type": "application/json",
            "schema": self._schema,
        }

        if self._sdk_client is not None:
            interaction = self._sdk_client.interactions.create(
                model=self.model,
                system_instruction=SYSTEM_PROMPT,
                input=input_payload,
                response_format=response_format,
                store=False,
            )
            return interaction.output_text or ""

        # Direct official Interactions API REST fallback (works on Python 3.9+)
        body = json.dumps(
            {
                "model": self.model,
                "system_instruction": SYSTEM_PROMPT,
                "input": input_payload,
                "response_format": response_format,
                "store": False,
            }
        ).encode("utf-8")
        req = urllib.request.Request(
            INTERACTIONS_REST_URL,
            data=body,
            method="POST",
            headers={
                "x-goog-api-key": self.api_key,
                "Content-Type": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            return _extract_output_text(data)
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")[:500]
            raise RuntimeError(f"Gemini API HTTP {e.code}: {err_body}") from e

    def analyze_batch(
        self,
        image_path: Path,
        page_numbers: List[int],
        doc_title: str = "",
        mode: str = "full",
        max_retries: int = 4,
    ) -> List[PageAnalysis]:
        image_bytes = image_path.read_bytes()
        image_b64 = base64.b64encode(image_bytes).decode("utf-8")

        pages_str = ", ".join(f"p.{n}" for n in page_numbers)
        mode_hint = (
            "Это контакт-лист с вырезками шапок актовых записей ЗАГС (фамилии до/после брака, имена, отчества, национальность, даты, номера актов)."
            if mode == "zags"
            else "Это полные страницы архивного документа (могут быть следственные дела, анкеты, протоколы, метрики, списки, справки, письма и т.д.)."
        )
        prompt = (
            f"Документ: {doc_title}\n"
            f"Страницы на изображении: {pages_str}\n"
            f"{mode_hint}\n"
            f"Разбери каждую страницу ({pages_str}) и верни структурированный JSON: кто, что, откуда."
        )

        last_err: Optional[Exception] = None
        for attempt in range(max_retries):
            try:
                text = self._call_interactions_api(prompt, image_b64)
                if not text:
                    raise RuntimeError("Пустой ответ от Gemini API")
                parsed = BatchPageAnalysis.model_validate_json(text)
                return parsed.pages
            except Exception as exc:
                last_err = exc
                if attempt < max_retries - 1:
                    sleep_s = min(30, 2 ** (attempt + 1))
                    time.sleep(sleep_s)
                else:
                    raise RuntimeError(
                        f"Ошибка анализа {image_path.name} ({pages_str}) после {max_retries} попыток: {last_err}"
                    ) from last_err
        return []
