from __future__ import annotations

import hashlib
import json
from typing import Any, Type

from openai import OpenAI
from psycopg.types.json import Jsonb

from config import get_settings, require_env
from db import fetch_one, execute


def _hash_payload(payload: Any) -> str:
    packed = json.dumps(payload, sort_keys=True, ensure_ascii=True)
    return hashlib.sha256(packed.encode("utf-8")).hexdigest()


def _hash_cache_key(model: str, prompt_version: str, input_hash: str) -> str:
    packed = f"{model}|{prompt_version}|{input_hash}"
    return hashlib.sha256(packed.encode("utf-8")).hexdigest()


def _get_cached(cache_key: str) -> dict | None:
    row = fetch_one(
        "SELECT response_json FROM llm_cache WHERE cache_key = %s",
        (cache_key,),
    )
    if not row:
        return None
    return row.get("response_json")


def _set_cached(cache_key: str, model: str, prompt_version: str, input_hash: str, response: dict) -> None:
    execute(
        """
        INSERT INTO llm_cache (cache_key, model_name, prompt_version, input_hash, response_json)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (cache_key) DO UPDATE SET
            response_json = EXCLUDED.response_json
        """,
        (cache_key, model, prompt_version, input_hash, Jsonb(response)),
    )


def call_llm_json(
    *,
    prompt_version: str,
    input_payload: dict,
    system_prompt: str,
    user_prompt: str,
    schema_model: Type[Any],
) -> tuple[dict, str]:
    settings = get_settings()
    api_key = require_env(settings.openai_api_key, "OPENAI_API_KEY")
    model = settings.openai_model or "gpt-4.1-mini"

    input_hash = _hash_payload(input_payload)
    cache_key = _hash_cache_key(model, prompt_version, input_hash)
    cached = _get_cached(cache_key)
    if cached:
        return cached, input_hash

    client = OpenAI(api_key=api_key)
    json_schema = schema_model.model_json_schema()

    def _call_with_schema() -> Any:
        return client.responses.create(
            model=model,
            input=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            response_format={
                "type": "json_schema",
                "json_schema": {
                    "name": "response_payload",
                    "schema": json_schema,
                    "strict": True,
                },
            },
            temperature=0.2,
            max_output_tokens=800,
        )

    try:
        response = _call_with_schema()
    except TypeError as exc:
        if "response_format" not in str(exc):
            raise
        schema_hint = json.dumps(json_schema, sort_keys=True, ensure_ascii=True)
        fallback_system = (
            f"{system_prompt}\n"
            "Return ONLY valid JSON that matches this schema:\n"
            f"{schema_hint}"
        )
        response = client.responses.create(
            model=model,
            input=[
                {"role": "system", "content": fallback_system},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.2,
            max_output_tokens=800,
        )

    output_text = getattr(response, "output_text", None)
    if not output_text:
        output_items = response.output or []
        if not output_items:
            raise RuntimeError("OpenAI response missing output_text")
        output_text = output_items[0].content[0].text

    try:
        data = json.loads(output_text)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"OpenAI response was not valid JSON: {exc}") from exc
    validated = schema_model.model_validate(data).model_dump()
    _set_cached(cache_key, model, prompt_version, input_hash, validated)
    return validated, input_hash


def hash_payload(payload: Any) -> str:
    return _hash_payload(payload)
