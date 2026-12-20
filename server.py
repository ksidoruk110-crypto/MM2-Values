import os
import json
import time
import threading
import requests

from datetime import datetime, timezone
from flask import Flask, jsonify, send_from_directory

app = Flask(__name__, static_folder="static")

CACHE_FILE = "mm2_cache.json"
CACHE_SECONDS = 1800

cache = {
    "items": [],
    "updated": None
}

lock = threading.Lock()


def load_cache():
    global cache

    try:
        with open(CACHE_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)

        if isinstance(data, dict):
            cache["items"] = data.get("items", [])
            cache["updated"] = data.get("updated")

    except (FileNotFoundError, json.JSONDecodeError):
        pass


def save_cache():
    with open(CACHE_FILE, "w", encoding="utf-8") as file:
        json.dump(cache, file, ensure_ascii=False, indent=2)


def get_public_items():
    """
    Здесь подключается публичный источник MM2.
    Пока проверенного открытого API без ключа нет.
    Не подставляем случайные цены и картинки.
    """
    return []


def refresh_items(force=False):
    with lock:
        items = get_public_items()

        cache["items"] = items
        cache["updated"] = datetime.now(
            timezone.utc
        ).isoformat()

        save_cache()

        return items


@app.route("/")
def index():
    return send_from_directory("static", "index.html")


@app.route("/api/items")
def api_items():
    if not cache["updated"]:
        load_cache()

    return jsonify({
        "items": cache["items"],
        "updated": cache["updated"],
        "source": "Public MM2 data",
        "message": (
            "Источник данных ещё не подключён. "
            "Цены не выдумываются."
        )
    })


@app.route("/api/refresh", methods=["POST"])
def api_refresh():
    try:
        items = refresh_items(force=True)

        return jsonify({
            "success": True,
            "count": len(items),
            "updated": cache["updated"]
        })

    except Exception as error:
        return jsonify({
            "success": False,
            "error": str(error)
        }), 500


if __name__ == "__main__":
    load_cache()

    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 10000))
    )
