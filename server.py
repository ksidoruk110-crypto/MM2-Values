
# -*- coding: utf-8 -*-
"""
MM2 VALUES — Pets & Non-Weapon Collectibles
Каталог питомцев и небоевых коллекционных предметов.
"""

import os
import json
import time
import threading
import requests

from flask import Flask, jsonify, send_from_directory

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATIC_DIR = os.path.join(BASE_DIR, "static")
CACHE_FILE = os.path.join(BASE_DIR, "mm2_cache.json")

API_URL = "https://api.rblxvalue.com/v2/items"
API_KEY = os.environ.get("MM2_API_KEY", "").strip()

os.makedirs(STATIC_DIR, exist_ok=True)

app = Flask(__name__, static_folder=STATIC_DIR)

session = requests.Session()
session.headers.update({
    "User-Agent": "MM2-Values-Website/1.0"
})

if API_KEY:
    session.headers["X-Api-Key"] = API_KEY

items = []
data_lock = threading.Lock()
refresh_lock = threading.Lock()

progress = {
    "running": False,
    "percent": 0,
    "message": "Ожидание",
    "loaded": 0,
    "total": 0,
    "updated": None
}


def set_progress(percent, message, loaded=0, total=0):
    progress.update({
        "percent": percent,
        "message": message,
        "loaded": loaded,
        "total": total
    })


def load_cache():
    global items

    if not os.path.exists(CACHE_FILE):
        return

    try:
        with open(CACHE_FILE, "r", encoding="utf-8") as file:
            cache = json.load(file)

        if cache.get("version") != 1:
            return

        with data_lock:
            items = cache.get("items", [])

        progress["updated"] = cache.get("updated")
        print("Кэш загружен:", len(items), "предметов")

    except Exception as error:
        print("Ошибка кэша:", error)


def save_cache():
    with data_lock:
        snapshot = list(items)

    payload = {
        "version": 1,
        "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
        "items": snapshot
    }

    temporary = CACHE_FILE + ".tmp"

    with open(temporary, "w", encoding="utf-8") as file:
        json.dump(payload, file, ensure_ascii=False, indent=2)

    os.replace(temporary, CACHE_FILE)
    progress["updated"] = payload["updated"]


def get_category_items(category):
    result = []
    offset = 0
    limit = 100

    while True:
        response = session.get(
            API_URL,
            params={
                "category": category,
                "limit": limit,
                "offset": offset
            },
            timeout=25
        )
        response.raise_for_status()

        data = response.json()
        batch = data.get("items", [])

        result.extend(batch)

        if len(batch) < limit:
            break

        offset += limit

        if offset >= 1000:
            break

    return result


def normalize_item(source):
    item_type = str(source.get("type") or "").strip().lower()

    # Не добавляем оружие и предметы оружейных категорий.
    if item_type not in ("pet", "pets", "misc"):
        return None

    name = str(source.get("name") or "").strip()

    if not name:
        return None

    rarity = str(source.get("category") or "Unknown").strip()

    return {
        "id": str(source.get("id") or source.get("slug") or name),
        "name": name,
        "category": "Pets" if item_type in ("pet", "pets") else "Other",
        "rarity": rarity.title(),
        "value": source.get("value"),
        "value_text": str(source.get("value") or "Не указано"),
        "demand": source.get("demand"),
        "trend": source.get("stability") or "Не указано",
        "image": source.get("image_url"),
        "detail_url": source.get("fandom_url")
    }


def refresh_data():
    global items

    if not refresh_lock.acquire(blocking=False):
        return

    progress["running"] = True

    try:
        set_progress(5, "Подключаемся к источнику...")

        if not API_KEY:
            raise RuntimeError(
                "Не задан MM2_API_KEY. Добавь API-ключ в настройки сервера."
            )

        collected = []

        # Запрашиваем только питомцев и miscellaneous.
        categories = ["pets", "misc"]

        for index, category in enumerate(categories):
            set_progress(
                10 + index * 35,
                "Загружаем категорию: " + category
            )

            source_items = get_category_items(category)

            for source in source_items:
                normalized = normalize_item(source)

                if normalized:
                    collected.append(normalized)

        # Убираем повторения.
        unique = {}

        for item in collected:
            unique[item["id"]] = item

        collected = list(unique.values())

        collected.sort(
            key=lambda item: (
                item["value"] is None,
                -(float(item["value"] or 0))
            )
        )

        set_progress(
            85,
            "Сохраняем каталог...",
            len(collected),
            len(collected)
        )

        with data_lock:
            items = collected

        save_cache()

        set_progress(
            100,
            "Каталог обновлён!",
            len(collected),
            len(collected)
        )

        print("Обновлено предметов:", len(collected))

    except Exception as error:
        print("Ошибка обновления:", error)
        set_progress(
            progress["percent"],
            "Ошибка: " + str(error)[:180],
            progress["loaded"],
            progress["total"]
        )

    finally:
        progress["running"] = False
        refresh_lock.release()


@app.route("/")
def index():
    return send_from_directory(STATIC_DIR, "index.html")


@app.route("/api/items")
def api_items():
    with data_lock:
        snapshot = list(items)

    return jsonify({
        "items": snapshot,
        "count": len(snapshot),
        "updated": progress["updated"]
    })


@app.route("/api/progress")
def api_progress():
    return jsonify(dict(progress))


@app.route("/api/status")
def api_status():
    return jsonify({
        "count": len(items),
        "running": progress["running"],
        "updated": progress["updated"]
    })


@app.route("/api/refresh", methods=["GET", "POST"])
def api_refresh():
    if not progress["running"]:
        threading.Thread(
            target=refresh_data,
            daemon=True
        ).start()

    return jsonify({"started": True})


if __name__ == "__main__":
    load_cache()

    if not items:
        threading.Thread(
            target=refresh_data,
            daemon=True
        ).start()

    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 5000)),
        debug=False
    )
