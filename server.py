
# -*- coding: utf-8 -*-
"""
MM2 VALUES — Trading Assistant
Source: Supreme Values — MM2 Pets
API key is NOT required.
"""

import json
import re
import threading
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup
from flask import Flask, jsonify, send_from_directory

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
CACHE_FILE = BASE_DIR / "mm2_cache.json"

SOURCE_URL = "https://supremevalues.com/mm2/pets"
PORT = int(__import__("os").environ.get("PORT", "5000"))

app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path="")

lock = threading.Lock()

cache = {
    "items": [],
    "updated": None,
    "source": "Supreme Values"
}

status = {
    "running": False,
    "progress": 0,
    "message": "Ожидание"
}


def load_cache():
    global cache

    try:
        data = json.loads(CACHE_FILE.read_text(encoding="utf-8"))

        if isinstance(data, dict) and isinstance(data.get("items"), list):
            with lock:
                cache = data

    except Exception:
        pass


def save_cache():
    with lock:
        data = dict(cache)

    temp = CACHE_FILE.with_suffix(".tmp")

    temp.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )

    temp.replace(CACHE_FILE)


def get_image(img):
    if not img:
        return ""

    url = (
        img.get("data-src")
        or img.get("data-lazy-src")
        or img.get("src")
        or ""
    )

    if url.startswith("//"):
        url = "https:" + url

    if url.startswith("/"):
        url = urljoin(SOURCE_URL, url)

    if not url.startswith("https://"):
        return ""

    return url


def get_item_container(img):
    node = img

    for _ in range(10):
        if node is None:
            break

        text = node.get_text(" ", strip=True)

        if (
            "Value" in text
            and "Demand" in text
            and "Rarity" in text
            and len(text) < 1800
        ):
            return node

        node = node.parent

    return None


def extract_number(pattern, text):
    match = re.search(pattern, text, re.IGNORECASE)

    if not match:
        return None

    try:
        return float(match.group(1))
    except (TypeError, ValueError):
        return None


def normalize_number(value):
    if value is None:
        return None

    if value.is_integer():
        return int(value)

    return value


def parse_pet(img):
    container = get_item_container(img)

    if container is None:
        return None

    text = container.get_text(" ", strip=True)

    alt = (img.get("alt") or "").strip()

    name = ""

    for link in container.find_all("a"):
        link_name = link.get_text(" ", strip=True)

        if link_name and len(link_name) < 70:
            name = link_name
            break

    if not name:
        name = alt

    if not name:
        return None

    value = extract_number(
        r"Value\s*[-:]\s*([\d,]+(?:\.\d+)?)",
        text
    )

    demand = extract_number(
        r"Demand\s*[-:]\s*([\d.]+)",
        text
    )

    rarity = extract_number(
        r"Rarity\s*[-:]\s*([\d.]+)",
        text
    )

    class_match = re.search(
        r"Class\s*[-:]\s*([A-Za-z]+)",
        text,
        re.IGNORECASE
    )

    stability_match = re.search(
        r"Stability\s*[-:]\s*([A-Za-z ]+?)(?:Demand|Rarity|Origin|Change|$)",
        text,
        re.IGNORECASE
    )

    rarity_name = (
        class_match.group(1).strip()
        if class_match else "Pet"
    )

    stability = (
        stability_match.group(1).strip()
        if stability_match else "Unknown"
    )

    image_url = get_image(img)

    return {
        "id": name.casefold().replace(" ", "-"),
        "name": name,
        "category": "Pets",
        "rarity": rarity_name,
        "rarity_score": normalize_number(rarity),
        "value": normalize_number(value),
        "demand": normalize_number(demand),
        "trend": stability,
        "image": image_url,
        "is_currency": False,
        "source": "Supreme Values"
    }


def fetch_pets():
    response = requests.get(
        SOURCE_URL,
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 Chrome/131.0 Safari/537.36"
            ),
            "Accept-Language": "en-US,en;q=0.9"
        },
        timeout=30
    )

    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")

    pets = []
    seen = set()

    for img in soup.find_all("img"):
        pet = parse_pet(img)

        if not pet:
            continue

        key = (
            pet["name"].casefold(),
            pet["value"]
        )

        if key in seen:
            continue

        seen.add(key)
        pets.append(pet)

    if not pets:
        raise RuntimeError(
            "Не удалось найти карточки питомцев на странице Supreme Values. "
            "Возможно, сайт изменил структуру или временно недоступен."
        )

    pets.sort(
        key=lambda item: (
            item["value"] is None,
            -(item["value"] or 0),
            item["name"].casefold()
        )
    )

    return pets


def refresh_worker():
    try:
        with lock:
            status.update(
                running=True,
                progress=10,
                message="Подключаемся к Supreme Values"
            )

        pets = fetch_pets()

        with lock:
            status.update(
                progress=80,
                message="Сохраняем каталог"
            )

            cache.update({
                "items": pets,
                "updated": datetime.now(
                    timezone.utc
                ).isoformat(timespec="seconds"),
                "source": "Supreme Values"
            })

        save_cache()

        with lock:
            status.update(
                running=False,
                progress=100,
                message=f"Загружено питомцев: {len(pets)}"
            )

    except Exception as error:
        with lock:
            status.update(
                running=False,
                progress=0,
                message=f"Ошибка обновления: {error}"
            )

    finally:
        pass


def start_refresh():
    with lock:
        if status["running"]:
            return False

        status.update(
            running=True,
            progress=1,
            message="Начинаем загрузку"
        )

    thread = threading.Thread(
        target=refresh_worker,
        daemon=True
    )

    thread.start()
    return True


@app.get("/")
def home():
    return send_from_directory(STATIC_DIR, "index.html")


@app.get("/api/items")
def api_items():
    with lock:
        return jsonify({
            "items": cache["items"],
            "updated": cache["updated"],
            "source": cache["source"]
        })


@app.get("/api/status")
def api_status():
    with lock:
        return jsonify({
            **status,
            "count": len(cache["items"]),
            "updated": cache["updated"]
        })


@app.get("/api/progress")
def api_progress():
    with lock:
        return jsonify(dict(status))


@app.post("/api/refresh")
def api_refresh():
    started = start_refresh()

    return jsonify({
        "ok": True,
        "started": started,
        "message": "Обновление запущено"
    })


load_cache()

if not cache["items"]:
    start_refresh()


if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=PORT
    )
