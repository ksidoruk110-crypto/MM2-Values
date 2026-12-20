
# -*- coding: utf-8 -*-
"""MM2 VALUES — Flask backend.
Data source: RBLXValue API v2.
"""

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

import requests
from flask import Flask, jsonify, send_from_directory

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
CACHE_FILE = BASE_DIR / "mm2_cache.json"
API_URL = "https://api.rblxvalue.com/v2/items"
API_KEY = os.environ.get("MM2_API_KEY", "").strip()
PORT = int(os.environ.get("PORT", "5000"))

app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path="")

_cache_lock = threading.Lock()
_refresh_lock = threading.Lock()
_cache = {"items": [], "updated": None, "source": "RBLXValue"}
_refresh_state = {"running": False, "progress": 0, "message": "Ожидание"}

CURRENCY_NAMES = {
    "coins", "diamonds", "snow tokens", "snowflake tokens",
    "candies", "candies (2024)", "candies (2025)", "candies (2026)",
    "candy", "tokens"
}


def load_cache():
    global _cache
    try:
        data = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            with _cache_lock:
                _cache = data
    except (OSError, ValueError, TypeError):
        pass


def save_cache():
    with _cache_lock:
        snapshot = dict(_cache)
    temp = CACHE_FILE.with_suffix(".tmp")
    temp.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )
    temp.replace(CACHE_FILE)


def normalize_item(raw):
    item_type = str(raw.get("type") or "").strip().casefold()

    # Разрешены только питомцы и прочие неоружейные предметы.
    if item_type not in {"pet", "pets", "misc"}:
        return None

    name = str(raw.get("name") or "").strip()
    if not name:
        return None

    normalized_name = name.casefold().strip()
    source_category = str(raw.get("category") or "").strip()

    if item_type in {"pet", "pets"}:
        display_category = "Pets"
    elif normalized_name in CURRENCY_NAMES or any(
        token in normalized_name
        for token in ("token", "candy", "coin", "diamond")
    ):
        display_category = "Currencies"
    else:
        display_category = "Other"

    value = raw.get("value")
    if value in ("", "N/A", "n/a", None):
        value = None
    else:
        try:
            value = float(value)
            if value.is_integer():
                value = int(value)
        except (TypeError, ValueError):
            value = None

    demand = raw.get("demand")
    try:
        demand = int(demand) if demand is not None else None
    except (TypeError, ValueError):
        demand = None

    rarity_score = raw.get("rarity")
    try:
        rarity_score = int(rarity_score) if rarity_score is not None else None
    except (TypeError, ValueError):
        rarity_score = None

    stability = str(raw.get("stability") or "").strip()
    rarity_label = (
        source_category.replace("_", " ").title()
        if source_category else ""
    )

    image = str(raw.get("image_url") or "").strip()
    if not image.startswith("https://"):
        image = ""

    item_id = raw.get(
        "id",
        raw.get("slug", name.casefold().replace(" ", "-"))
    )

    return {
        "id": str(item_id),
        "name": name,
        "category": display_category,
        "rarity": rarity_label,
        "rarity_score": rarity_score,
        "value": value,
        "demand": demand,
        "trend": stability,
        "image": image,
        "detail_url": raw.get("fandom_url") or "",
        "last_updated": raw.get("last_updated"),
        "is_currency": display_category == "Currencies",
        "source": "RBLXValue"
    }


def fetch_category(category, session):
    collected = []
    offset = 0
    limit = 100

    while offset < 1000:
        response = session.get(
            API_URL,
            params={
                "category": category,
                "limit": limit,
                "offset": offset
            },
            timeout=25,
        )
        response.raise_for_status()
        payload = response.json()
        page = payload.get("items", [])

        if not isinstance(page, list) or not page:
            break

        collected.extend(page)
        offset += len(page)

        total = payload.get("total")
        if total is not None and offset >= int(total):
            break

        if len(page) < limit:
            break

    return collected


def refresh_worker():
    if not _refresh_lock.acquire(blocking=False):
        return

    try:
        if not API_KEY:
            raise RuntimeError(
                "Не задан MM2_API_KEY. Добавь ключ в Render → Environment. "
                "Не отправляй ключ в чат и не вставляй его в index.html."
            )

        with _cache_lock:
            _refresh_state.update(
                running=True,
                progress=3,
                message="Подключаемся к источнику"
            )

        session = requests.Session()
        session.headers.update({
            "X-Api-Key": API_KEY,
            "User-Agent": "MM2-Values-Community-Site/1.0"
        })

        raw_items = []

        for idx, category in enumerate(("pets", "misc"), start=1):
            with _cache_lock:
                _refresh_state.update(
                    progress=10 + idx * 25,
                    message=f"Загружаем {category}"
                )

            raw_items.extend(fetch_category(category, session))

        normalized = []
        seen = set()

        for raw in raw_items:
            item = normalize_item(raw)
            if not item:
                continue

            unique_key = (
                item["name"].casefold(),
                item["category"]
            )

            if unique_key in seen:
                continue

            seen.add(unique_key)
            normalized.append(item)

        normalized.sort(
            key=lambda x: (
                x["value"] is None,
                -(x["value"] or 0),
                x["name"].casefold()
            )
        )

        with _cache_lock:
            _cache.update({
                "items": normalized,
                "updated": datetime.now(
                    timezone.utc
                ).astimezone().isoformat(timespec="seconds"),
                "source": "RBLXValue",
            })

            _refresh_state.update(
                running=False,
                progress=100,
                message=f"Готово: {len(normalized)} предметов"
            )

        save_cache()

    except Exception as exc:
        with _cache_lock:
            _refresh_state.update(
                running=False,
                message=f"Ошибка обновления: {exc}"
            )

    finally:
        _refresh_lock.release()


def start_refresh():
    with _cache_lock:
        if _refresh_state["running"]:
            return False

        _refresh_state.update(
            running=True,
            progress=1,
            message="Запускаем обновление"
        )

    threading.Thread(
        target=refresh_worker,
        daemon=True
    ).start()

    return True


@app.get("/")
def home():
    return send_from_directory(STATIC_DIR, "index.html")


@app.get("/api/items")
def api_items():
    with _cache_lock:
        return jsonify({
            "items": _cache.get("items", []),
            "updated": _cache.get("updated"),
            "source": "Data from rblxvalue.com",
        })


@app.get("/api/status")
def api_status():
    with _cache_lock:
        return jsonify(
            dict(
                _refresh_state,
                updated=_cache.get("updated"),
                count=len(_cache.get("items", []))
            )
        )


@app.get("/api/progress")
def api_progress():
    with _cache_lock:
        return jsonify(dict(_refresh_state))


@app.post("/api/refresh")
def api_refresh():
    started = start_refresh()

    return jsonify({
        "ok": True,
        "started": started,
        "message": (
            "Обновление запущено"
            if started else "Обновление уже выполняется"
        )
    })


load_cache()

if not _cache.get("items"):
    start_refresh()


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=PORT)
