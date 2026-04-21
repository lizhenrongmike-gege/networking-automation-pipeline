import json
import os
from pathlib import Path


EXPERIENCE_BULLETS_PATH = os.getenv(
    "EXPERIENCE_BULLETS_PATH",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "experience_bullets.json"),
)

_POOL_CACHE: dict[str, tuple[float, list[dict]]] = {}


def load_experience_pool() -> list[dict]:
    path = Path(EXPERIENCE_BULLETS_PATH)
    if not path.exists():
        raise RuntimeError(f"experience_bullets file missing: {path}")

    stat = path.stat()
    cache_key = str(path)
    cached = _POOL_CACHE.get(cache_key)
    if cached and cached[0] == stat.st_mtime:
        return cached[1]

    with path.open("r", encoding="utf-8") as f:
        payload = json.load(f)

    experiences = payload.get("experiences")
    if not isinstance(experiences, list):
        raise RuntimeError("experience_bullets must contain an experiences array")

    seen = set()
    for item in experiences:
        if not isinstance(item, dict):
            raise RuntimeError("experience entries must be objects")
        item_id = item.get("id")
        if not item_id:
            raise RuntimeError("experience entry missing id")
        if item_id in seen:
            raise RuntimeError(f"duplicate experience id: {item_id}")
        seen.add(item_id)
        if not item.get("proof_line"):
            raise RuntimeError(f"experience {item_id} missing proof_line")
        if not item.get("source_ledger_id"):
            raise RuntimeError(f"experience {item_id} missing source_ledger_id")
        tags = item.get("tags")
        if not isinstance(tags, list) or not tags:
            raise RuntimeError(f"experience {item_id} missing tags")

    _POOL_CACHE[cache_key] = (stat.st_mtime, experiences)
    return experiences
