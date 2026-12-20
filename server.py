
# -*- coding: utf-8 -*-
"""
MM2 VALUES — Trading Assistant
Source: MM2Values.com — Pets
"""

import os
import re
import json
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

SOURCE_URL = "https://www.mm2values.com/?p=pets"
SOURCE_NAME = "MM2Values.com"
PORT = int(os.environ.get("PORT", "5000"))

app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path="")

lock = threading.Lock()

cache = {
    "items": [],
    "updated": None,
    "source": SOURCE_NAME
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
                cache.update(data)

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
    if img is None:
        return ""

    url = (
        img.get("data-src")
        or img.get("data-lazy-src")
        or img.get("data-original")
        or img.get("src")
        or ""
    )

    if url.startswith("//"):
        url = "https:" + url

    if url:
        url = urljoin(SOURCE_URL, url)

    if not url.startswith("https://"):
        return ""

    return url


def find_card(img):
    node = img

    for _ in range(12):
        if node is None:
            break

        text = node.get_text(" ", strip=True)

        if (
            re.search(r"\bValue\s*:", text, re.I)
            and len(text) < 1200
        ):
            return node

        node = node.parent

    return None


def parse_number(pattern, text):
    match = re.search(pattern, text, re.I)

    if not match:
        return None

    try:
        return float(match.group(1))
    except (ValueError, TypeError):
        return None


def clean_name(raw_name, img):
    name = re.sub(r"\s+", " ", raw_name).strip()

    name = re.sub(
        r"^(?:TIER\s+\d+\s*)?",
        "",
        name,
        flags=re.I
    )

    name = re.sub(r"^Image\s*", "", name, flags=re.I)
    name = name.strip(" -|:")

    alt = (img.get("alt") or "").strip()

    if not name or name.lower() == "image":
        if alt and alt.lower() != "image":
            name = alt

    if name.lower().startswith("image "):
        name = name[6:].strip()

    if len(name) > 70:
        return ""

    return name


def parse_pet(img):
    card = find_card(img)

    if card is None:
        return None

    text = card.get_text(" ", strip=True)

    value_match = re.search(
        r"\bValue\s*:\s*(.*?)(?=\s+Range\s*:|\s+Demand\s*:|$)",
        text,
        re.I
    )

    if not value_match:
        return None

    raw_name = text[:value_match.start()]
    name = clean_name(raw_name, img)

    if not name:
        return None

    value_label = value_match.group(1).strip()

    numeric_value = parse_number(
        r"^\s*([\d,]+(?:\.\d+)?)",
        value_label.replace(",", "")
    )

    if numeric_value is not None:
        value_label = str(
            int(numeric_value)
            if numeric_value.is_integer()
            else numeric_value
        )

    demand = parse_number(
        r"\bDemand\s*:\s*([\d.]+)",
        text
    )

    rarity_score = parse_number(
        r"\bRarity\s*:\s*([\d.]+)",
        text
    )

    stability_match = re.search(
        r"\bStability\s*:\s*([A-Za-z -]+)",
        text,
        re.I
    )

    stability = (
        stability_match.group(1).strip()
        if stability_match
        else "Unknown"
    )

    image_url = get_image(img)

    slug = re.sub(
        r"[^a-z0-9]+",
        "-",
        name.casefold()
    ).strip("-")

    return {
        "id": slug,
        "name": name,
        "category": "Pets",
        "rarity": "Pet",
        "rarity_score": rarity_score,
        "value": (
            int(numeric_value)
            if numeric_value is not None and numeric_value.is_integer()
            else numeric_value
        ),
        "value_label": value_label,
        "demand": demand,
        "trend": stability,
        "image": image_url,
        "is_currency": False,
        "source": SOURCE_NAME
    }


def fetch_pets():
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36"
        ),
        "Accept": (
            "text/html,application/xhtml+xml,"
            "application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8"
        ),
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://www.mm2values.com/"
    }

    response = requests.get(
        SOURCE_URL,
        headers=headers,
        timeout=35
    )

    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")

    pets = []
    seen = set()

    for img in soup.find_all("img"):
        pet = parse_pet(img)

        if not pet:
            continue

        key = pet["id"]

        if key in seen:
            continue

        seen.add(key)
        pets.append(pet)

    if not pets:
        raise RuntimeError(
            "Страница открылась, но карточки питомцев не найдены. "
            "Возможно, сайт изменил HTML."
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
                message="Подключаемся к источнику питомцев"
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
                "source": SOURCE_NAME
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


def start_refresh():
    with lock:
        if status["running"]:
            return False

        status.update(
            running=True,
            progress=1,
            message="Начинаем загрузку"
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
