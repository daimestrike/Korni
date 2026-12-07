from __future__ import annotations

import base64
import json
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import AppConfig, resolve_provider_name
from .models import BatchPageAnalysis, PageAnalysis

INTERACTIONS_REST_URL = "https://generativelanguage.googleapis.com/v1/interactions"
GIGACHAT_OAUTH_URL = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"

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

JSON_FORMAT_INSTRUCTIONS = """
Верни ТОЛЬКО валидный JSON (без пояснений и без markdown-обёрток) следующей структуры:
{
  "pages": [
    {
      "page_number": 1,
      "doc_type": "marriage_record | birth_record | death_record | nkvd_case | metric_book | list_or_census | certificate | letter | cover_or_index | blank | other",
      "date_text": "18.02.1937",
      "year": 1937,
      "act_or_case_number": "207",
      "archive_ref": "ДАОО Р-8085-9-56",
      "places": ["Одесса", "Ильичёвский район"],
      "people": [
        {
          "surname": "Бас",
          "alt_surname": "",
          "given_name": "Алексей",
          "patronymic": "Кондратьевич",
          "role": "жених",
          "birth_or_age": "24 года",
          "nationality": "украинец",
          "origin_or_address": "г. Одесса, ул. Средняя 19",
          "occupation_or_notes": "слесарь"
        }
      ],
      "summary": "Краткая суть записи на русском.",
      "confidence": "high | medium | low"
    }
  ]
}
"""


def extract_json_block(text: str) -> str:
    """Extract raw JSON object from model output, stripping markdown code fences if present."""
    s = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", s, flags=re.DOTALL | re.IGNORECASE)
    if m:
        return m.group(1).strip()
    start = s.find("{")
    end = s.rfind("}")
    if start != -1 and end != -1 and end > start:
        return s[start : end + 1]
    return s


def _extract_gemini_output_text(resp_json: Dict[str, Any]) -> str:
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


def build_multipart_form_data(
    fields: Dict[str, str],
    file_field: str,
    filename: str,
    file_bytes: bytes,
    content_type: str = "image/jpeg",
) -> tuple[bytes, str]:
    """Encode multipart/form-data body using stdlib only."""
    boundary = f"----ArchivisionBoundary{uuid.uuid4().hex}"
    chunks: List[bytes] = []
    for k, v in fields.items():
        chunks.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{k}"\r\n\r\n'
                f"{v}\r\n"
            ).encode("utf-8")
        )
    chunks.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="{file_field}"; filename="{filename}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode("utf-8")
    )
    chunks.append(file_bytes)
    chunks.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


class BaseArchiveAnalyzer:
    provider_name: str = "base"

    def __init__(self, model: str) -> None:
        self.model = model

    def _build_prompt(self, page_numbers: List[int], doc_title: str, mode: str, include_json_example: bool) -> str:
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
        if include_json_example:
            prompt += "\n" + JSON_FORMAT_INSTRUCTIONS
        return prompt

    def _send_request(self, prompt: str, image_path: Path, image_bytes: bytes) -> str:
        raise NotImplementedError

    def analyze_batch(
        self,
        image_path: Path,
        page_numbers: List[int],
        doc_title: str = "",
        mode: str = "full",
        max_retries: int = 4,
    ) -> List[PageAnalysis]:
        image_bytes = image_path.read_bytes()
        include_example = self.provider_name != "gemini"
        prompt = self._build_prompt(page_numbers, doc_title, mode, include_json_example=include_example)
        pages_str = ", ".join(f"p.{n}" for n in page_numbers)

        last_err: Optional[Exception] = None
        for attempt in range(max_retries):
            try:
                raw_text = self._send_request(prompt, image_path, image_bytes)
                if not raw_text:
                    raise RuntimeError(f"Пустой ответ от API ({self.provider_name})")
                clean_json = extract_json_block(raw_text)
                parsed = BatchPageAnalysis.model_validate_json(clean_json)
                return parsed.pages
            except Exception as exc:
                last_err = exc
                if attempt < max_retries - 1:
                    time.sleep(min(30, 2 ** (attempt + 1)))
                else:
                    raise RuntimeError(
                        f"Ошибка анализа [{self.provider_name}/{self.model}] {image_path.name} ({pages_str}) "
                        f"после {max_retries} попыток: {last_err}"
                    ) from last_err
        return []


class GeminiArchiveAnalyzer(BaseArchiveAnalyzer):
    provider_name = "gemini"

    def __init__(self, api_key: str, model: str = "gemini-4-hydrogen") -> None:
        super().__init__(model)
        if not api_key:
            raise ValueError(
                "Не задан API-ключ Gemini. Укажите GEMINI_API_KEY "
                "или выполните: ./archivist config --provider gemini --api-key ВАШ_КЛЮЧ"
            )
        self.api_key = api_key
        self._schema = BatchPageAnalysis.model_json_schema()
        self._sdk_client = None
        try:
            from google import genai  # type: ignore

            client = genai.Client(api_key=api_key)
            if hasattr(client, "interactions"):
                self._sdk_client = client
        except Exception:
            self._sdk_client = None

    def _send_request(self, prompt: str, image_path: Path, image_bytes: bytes) -> str:
        image_b64 = base64.b64encode(image_bytes).decode("utf-8")
        input_payload = [
            {"type": "text", "text": prompt},
            {"type": "image", "data": image_b64, "mime_type": "image/jpeg"},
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
            return _extract_gemini_output_text(data)
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")[:500]
            raise RuntimeError(f"Gemini API HTTP {e.code}: {err_body}") from e


class OpenAICompatibleAnalyzer(BaseArchiveAnalyzer):
    """Works with OpenAI, OpenRouter, Ollama, LM Studio, vLLM, ProxyAPI, DeepSeek, etc."""

    provider_name = "openai"

    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str = "https://api.openai.com/v1",
        provider_label: str = "openai",
        extra_headers: Optional[Dict[str, str]] = None,
        auth_scheme: str = "Bearer",
        require_key: bool = True,
    ) -> None:
        super().__init__(model)
        self.provider_name = provider_label
        if require_key and not api_key:
            raise ValueError(
                f"Не задан API-ключ для провайдера '{provider_label}'. "
                f"Выполните: ./archivist config --provider {provider_label} --api-key ВАШ_КЛЮЧ"
            )
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.extra_headers = extra_headers or {}
        self.auth_scheme = auth_scheme

    def _build_chat_payload(self, prompt: str, image_b64: str, use_json_mode: bool = True) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "model": self.model,
            "temperature": 0.1,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:image/jpeg;base64,{image_b64}",
                                "detail": "high",
                            },
                        },
                    ],
                },
            ],
        }
        if use_json_mode:
            payload["response_format"] = {"type": "json_object"}
        return payload

    def _send_request(self, prompt: str, image_path: Path, image_bytes: bytes) -> str:
        image_b64 = base64.b64encode(image_bytes).decode("utf-8")
        url = f"{self.base_url}/chat/completions"
        headers = {"Content-Type": "application/json", **self.extra_headers}
        if self.api_key:
            headers["Authorization"] = f"{self.auth_scheme} {self.api_key}"

        for use_json_mode in (True, False):
            body = json.dumps(self._build_chat_payload(prompt, image_b64, use_json_mode=use_json_mode)).encode("utf-8")
            req = urllib.request.Request(url, data=body, method="POST", headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=180) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                choices = data.get("choices") or []
                if not choices:
                    raise RuntimeError(f"Нет choices в ответе {self.provider_name}: {str(data)[:300]}")
                msg = choices[0].get("message") or {}
                content = msg.get("content") or ""
                if isinstance(content, list):
                    content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
                return str(content)
            except urllib.error.HTTPError as e:
                err_body = e.read().decode("utf-8", errors="replace")[:500]
                # Some OpenAI-compatible servers reject response_format=json_object on vision calls; retry without it
                if use_json_mode and e.code == 400 and "response_format" in err_body.lower():
                    continue
                raise RuntimeError(f"{self.provider_name} API HTTP {e.code}: {err_body}") from e
        return ""


class YandexArchiveAnalyzer(OpenAICompatibleAnalyzer):
    """Yandex Cloud AI Studio (Алиса / YandexGPT / Vision models) via OpenAI-compatible API."""

    provider_name = "yandex"

    def __init__(
        self,
        api_key: str,
        model: str = "qwen3.6-35b-a3b",
        folder_id: Optional[str] = None,
        base_url: str = "https://ai.api.cloud.yandex.net/v1",
    ) -> None:
        if not folder_id and not model.startswith("gpt://"):
            raise ValueError(
                "Для Яндекс AI Studio / Алисы нужен ID каталога (folder_id). "
                "Укажите YANDEX_FOLDER_ID или выполните: "
                "./archivist config --provider yandex --api-key КЛЮЧ --folder-id ВАШ_FOLDER_ID"
            )
        full_model = model if model.startswith("gpt://") else f"gpt://{folder_id}/{model}"
        extra_headers: Dict[str, str] = {}
        if folder_id:
            extra_headers["OpenAI-Project"] = folder_id
        # Yandex Cloud accepts both Api-Key and Bearer on ai.api.cloud.yandex.net/v1; Api-Key is canonical for API keys
        auth_scheme = "Bearer" if api_key.startswith("t1.") else "Api-Key"
        super().__init__(
            api_key=api_key,
            model=full_model,
            base_url=base_url,
            provider_label="yandex",
            extra_headers=extra_headers,
            auth_scheme=auth_scheme,
            require_key=True,
        )


class GigaChatArchiveAnalyzer(BaseArchiveAnalyzer):
    """Sber GigaChat API (OAuth2 + /files image upload + /chat/completions attachments)."""

    provider_name = "gigachat"

    def __init__(
        self,
        auth_key: str,
        model: str = "GigaChat-2-Max",
        scope: str = "GIGACHAT_API_PERS",
        base_url: str = "https://gigachat.devices.sberbank.ru/api/v1",
        verify_ssl: bool = False,
    ) -> None:
        super().__init__(model)
        if not auth_key:
            raise ValueError(
                "Не задан Authorization Key для Сбер GigaChat. Укажите GIGACHAT_AUTH_KEY "
                "или выполните: ./archivist config --provider gigachat --api-key ВАШ_AUTH_KEY"
            )
        self.auth_key = auth_key.strip()
        self.scope = scope
        self.base_url = base_url.rstrip("/")
        self._ssl_ctx: Optional[ssl.SSLContext] = None
        if not verify_ssl:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            self._ssl_ctx = ctx
        self._token: Optional[str] = None
        self._token_expires_at: float = 0.0
        self._token_lock = threading.Lock()

    def _get_access_token(self) -> str:
        with self._token_lock:
            now = time.time()
            if self._token and now < self._token_expires_at - 60:
                return self._token

            body = urllib.parse.urlencode({"scope": self.scope}).encode("utf-8")
            req = urllib.request.Request(
                GIGACHAT_OAUTH_URL,
                data=body,
                method="POST",
                headers={
                    "Authorization": f"Basic {self.auth_key}",
                    "RqUID": str(uuid.uuid4()),
                    "Content-Type": "application/x-www-form-urlencoded",
                    "Accept": "application/json",
                },
            )
            try:
                with urllib.request.urlopen(req, timeout=30, context=self._ssl_ctx) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                err_body = e.read().decode("utf-8", errors="replace")[:500]
                raise RuntimeError(f"GigaChat OAuth HTTP {e.code}: {err_body}") from e

            self._token = data["access_token"]
            expires_ms = data.get("expires_at")
            self._token_expires_at = (expires_ms / 1000.0) if expires_ms else (now + 1700)
            return self._token

    def _upload_image(self, token: str, filename: str, image_bytes: bytes) -> str:
        body, content_type = build_multipart_form_data(
            fields={"purpose": "general"},
            file_field="file",
            filename=filename,
            file_bytes=image_bytes,
            content_type="image/jpeg",
        )
        req = urllib.request.Request(
            f"{self.base_url}/files",
            data=body,
            method="POST",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": content_type,
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=60, context=self._ssl_ctx) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            return str(data["id"])
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")[:500]
            raise RuntimeError(f"GigaChat /files HTTP {e.code}: {err_body}") from e

    def _send_request(self, prompt: str, image_path: Path, image_bytes: bytes) -> str:
        token = self._get_access_token()
        file_id = self._upload_image(token, image_path.name, image_bytes)
        payload = {
            "model": self.model,
            "temperature": 0.1,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": prompt,
                    "attachments": [file_id],
                },
            ],
        }
        req = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=180, context=self._ssl_ctx) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            choices = data.get("choices") or []
            if not choices:
                raise RuntimeError(f"Нет choices в ответе GigaChat: {str(data)[:300]}")
            return str((choices[0].get("message") or {}).get("content") or "")
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")[:500]
            if e.code == 401:
                with self._token_lock:
                    self._token = None
            raise RuntimeError(f"GigaChat chat HTTP {e.code}: {err_body}") from e


def create_analyzer(
    cfg: AppConfig,
    provider_override: Optional[str] = None,
    model_override: Optional[str] = None,
    base_url_override: Optional[str] = None,
    folder_id_override: Optional[str] = None,
) -> BaseArchiveAnalyzer:
    prov = resolve_provider_name(provider_override or cfg.provider)
    model = cfg.effective_model(override=model_override, provider=prov)
    base_url = cfg.effective_base_url(override=base_url_override, provider=prov)
    api_key = cfg.effective_api_key(provider=prov)
    folder_id = folder_id_override or cfg.folder_id

    if prov == "gemini":
        return GeminiArchiveAnalyzer(api_key=api_key, model=model)
    if prov == "gigachat":
        return GigaChatArchiveAnalyzer(
            auth_key=api_key,
            model=model,
            scope=cfg.gigachat_scope,
            base_url=base_url,
            verify_ssl=cfg.gigachat_verify_ssl,
        )
    if prov == "yandex":
        return YandexArchiveAnalyzer(
            api_key=api_key,
            model=model,
            folder_id=folder_id,
            base_url=base_url,
        )
    if prov == "ollama":
        return OpenAICompatibleAnalyzer(
            api_key=api_key or "ollama",
            model=model,
            base_url=base_url,
            provider_label="ollama",
            require_key=False,
        )
    # openai / openrouter / custom OpenAI-compatible
    return OpenAICompatibleAnalyzer(
        api_key=api_key,
        model=model,
        base_url=base_url,
        provider_label=prov,
        require_key=True,
    )
