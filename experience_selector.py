import json
import os
from copy import deepcopy
from pathlib import Path

from openai import OpenAI
from pydantic import BaseModel, Field


EXPERIENCE_BULLETS_PATH = os.getenv(
    "EXPERIENCE_BULLETS_PATH",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "experience_bullets.json"),
)

client: OpenAI | None = None
_SELECTOR_MODEL = os.getenv("EXPERIENCE_SELECTOR_MODEL", "gpt-4o-mini")

_POOL_CACHE: dict[str, tuple[float, list[dict]]] = {}


class SelectorOutput(BaseModel):
    chosen_experience_id: str = Field(description="The id of the selected curated experience.")


_SELECTOR_SYSTEM_PROMPT = """You pair a cold-email icebreaker with one pre-written experience bullet.

Rules:
- Pick the experience whose topic best matches what the icebreaker is about.
- Return only the id. No explanation.
- If nothing matches closely, return the experience you'd least regret using - do not refuse.

Output JSON schema: {"chosen_experience_id": "<id>"}"""


def _get_selector_client() -> OpenAI:
    global client
    if client is None:
        client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))
    return client


def load_experience_pool() -> list[dict]:
    path = Path(EXPERIENCE_BULLETS_PATH)
    if not path.exists():
        raise RuntimeError(f"experience_bullets file missing: {path}")

    stat = path.stat()
    cache_key = str(path)
    cached = _POOL_CACHE.get(cache_key)
    if cached and cached[0] == stat.st_mtime:
        return deepcopy(cached[1])

    try:
        with path.open("r", encoding="utf-8") as f:
            payload = json.load(f)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"invalid JSON in experience_bullets file: {path}") from exc

    if not isinstance(payload, dict):
        raise RuntimeError("experience_bullets must be a JSON object")
    experiences = payload.get("experiences")
    if not isinstance(experiences, list):
        raise RuntimeError("experience_bullets must contain an experiences array")

    seen = set()
    validated_experiences: list[dict] = []
    for item in experiences:
        if not isinstance(item, dict):
            raise RuntimeError("experience entries must be objects")
        item_id = _require_non_empty_string(
            item,
            "id",
            "experience entry id must be a non-empty string",
        )
        if item_id in seen:
            raise RuntimeError(f"duplicate experience id: {item_id}")
        seen.add(item_id)
        proof_line = _require_non_empty_string(
            item,
            "proof_line",
            f"experience {item_id} proof_line must be a non-empty string",
        )
        source_ledger_id = _require_non_empty_string(
            item,
            "source_ledger_id",
            f"experience {item_id} source_ledger_id must be a non-empty string",
        )
        tags = item.get("tags")
        if not isinstance(tags, list) or not tags:
            raise RuntimeError(f"experience {item_id} missing tags")
        if any(not isinstance(tag, str) or not tag for tag in tags):
            raise RuntimeError(f"experience {item_id} tags must be non-empty strings")

        validated_experiences.append(
            {
                "id": item_id,
                "tags": list(tags),
                "proof_line": proof_line,
                "source_ledger_id": source_ledger_id,
            }
        )

    _POOL_CACHE[cache_key] = (stat.st_mtime, validated_experiences)
    return deepcopy(validated_experiences)


def _call_selector_llm(
    *,
    icebreaker_text: str,
    experiences: list[dict],
    recipient_ctx: dict | None = None,
) -> str:
    compact_experiences = [
        {
            "id": item["id"],
            "tags": item["tags"],
            "proof_line": item["proof_line"],
        }
        for item in experiences
    ]
    user_payload = {
        "icebreaker_text": icebreaker_text,
        "recipient_role": (recipient_ctx or {}).get("recipient_role", ""),
        "jd_title": (recipient_ctx or {}).get("jd_title", ""),
        "experiences": compact_experiences,
    }
    response = _get_selector_client().beta.chat.completions.parse(
        model=_SELECTOR_MODEL,
        messages=[
            {"role": "system", "content": _SELECTOR_SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
        ],
        response_format=SelectorOutput,
        temperature=0.2,
        timeout=8,
    )
    return response.choices[0].message.parsed.chosen_experience_id


def _require_non_empty_string(item: dict, key: str, error_message: str) -> str:
    value = item.get(key)
    if not isinstance(value, str) or not value.strip():
        raise RuntimeError(error_message)
    return value
