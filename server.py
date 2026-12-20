import os
import time
import threading
import requests

from datetime import datetime, timezone
from flask import Flask, jsonify, send_from_directory

app = Flask(__name__, static_folder="static")

API_URL = "https://api.rblxvalue.com/v2/items"
API_KEY = os.environ.get("MM2_API_KEY", "").strip()

CACHE = {
    "items": [],
    "updated": None
}

LOCK = threading.Lock()
LAST_REFRESH = 0
CACHE_SECONDS = 60 * 30


def get_api_items(category):
    """Получает одну категорию предметов."""

    if not API_KEY:
        raise RuntimeError(
            "Не задан MM2_API_KEY в настройках Render."
        )

    headers = {
        "X-Api-Key": API_KEY
    }

    result = []
    offset = 0
    limit = 100

    while True:
        params = {
            "category": category,
            "limit": limit,
            "offset": offset
        }

        response = requests.get(
            API_URL,
            headers=headers,
            params=params,
            timeout=25
        )

        response.raise_for_status()
        data = response.json()

        batch = data.get("items", [])
        result.extend(batch)

        if len(batch) < limit:
            break

        offset += limit

        if offset >= int(data.get("total", 0)):
            break

    return result


def convert_item(item):
    """Приводит предмет к формату сайта."""

    item_type = str(item.get("type") or "").lower()
    source_category = str(item.get("category") or "").lower()

    if item_type == "pet" or source_category == "pets":
        category = "Pets"
    elif item_type == "misc" or source_category == "misc":
        category = "Other"
    else:
        return None

    value = item.get("value")
    demand = item.get("demand")
    rarity_score = item.get("rarity")

    return {
        "id": str(item.get("id") or item.get("slug") or item.get("name")),
        "name": item.get("name") or "Unknown",
        "category": category,

        # Числовая оценка редкости из источника.
        "rarity": (
            f"Rarity {rarity_score}/10"
            if rarity_score is not None
            else "Не указана"
        ),

        "value": value,
        "demand": demand,
        "trend": item.get("stability") or "Не указано",

        # Настоящая ссылка на изображение предмета.
        "image": item.get("image_url"),

        "updated": item.get("last_updated")
    }


def refresh_items(force=False):
    global LAST_REFRESH

    with LOCK:
        now = time.time()

        if not force and now - LAST_REFRESH < CACHE_SECONDS:
            return

        pets = get_api_items("pets")
        misc = get_api_items("misc")

        converted = []

        for raw_item in pets + misc:
            item = convert_item(raw_item)

            if item:
                converted.append(item)

        converted.sort(
            key=lambda x: float(x["value"] or 0),
            reverse=True
        )

        CACHE["items"] = converted
        CACHE["updated"] = datetime.now(
            timezone.utc
        ).isoformat()

        LAST_REFRESH = now


@app.route("/")
def index():
    return send_from_directory("static", "index.html")


@app.route("/api/items")
def api_items():
    try:
        if not CACHE["items"]:
            refresh_items(force=True)

        return jsonify({
            "items": CACHE["items"],
            "updated": CACHE["updated"],
            "credit": "Data from rblxvalue.com"
        })

    except Exception as error:
        return jsonify({
            "items": CACHE["items"],
            "updated": CACHE["updated"],
            "error": str(error)
        }), 500


@app.route("/api/refresh", methods=["POST"])
def api_refresh():
    try:
        refresh_items(force=True)

        return jsonify({
            "success": True,
            "count": len(CACHE["items"]),
            "updated": CACHE["updated"]
        })

    except Exception as error:
        return jsonify({
            "success": False,
            "error": str(error)
        }), 500


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 10000))
    )
