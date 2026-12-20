
# -*- coding: utf-8 -*-
"""
MM2 VALUES — каталог питомцев и прочих коллекционных предметов
Источник: MM2Values.com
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

SOURCE_URLS = {
    "Pets": "https://www.mm2values.com/?p=pets",
    "Other": "https://www.mm2values.com/?p=misc",
}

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


def get_image(img, page_url):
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

    url = urljoin(page_url, url)

    if not url.startswith("https://"):
        return ""

    return url


def find_card(img):
    node = img

    for _ in range(10):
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
        return float(match.group(1).replace(",", ""))
    except (ValueError, TypeError):
        return None


def clean_name(raw_name, img):
    name = re.sub(r"\s+", " ", raw_name).strip()
    name = re.sub(r"^Image\s*", "", name, flags=re.I)
    name = name.strip(" -|:")

    alt = (img.get("alt") or "").strip()

    if (not name or name.lower() == "image") and alt:
        name = alt

    if name.lower().startswith("image "):
        name = name[6:].strip()

    if not name or len(name) > 70:
        return ""

    return name


def parse_item(img, category, page_url):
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

    name = clean_name(text[:value_match.start()], img)

    if not name:
        return None

    value_label = value_match.group(1).strip()

    numeric_value = parse_number(
        r"^\s*([\d,]+(?:\.\d+)?)",
        value_label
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

    image_url = get_image(img, page_url)

    slug = re.sub(
        r"[^a-z0-9]+",
        "-",
        name.casefold()
    ).strip("-")

    return {
        "id": category.lower() + "-" + slug,
        "name": name,
        "category": category,
        "rarity": "Pet" if category == "Pets" else "Other",
        "rarity_score": rarity_score,
        "value": numeric_value,
        "value_label": value_label,
        "demand": demand,
        "trend": stability,
        "image": image_url,
        "is_currency": False,
        "source": SOURCE_NAME
    }


def fetch_category(category, page_url):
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
        page_url,
        headers=headers,
        timeout=35
    )
    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")

    items = []
    seen = set()

    for img in soup.find_all("img"):
        item = parse_item(img, category, page_url)

        if not item:
            continue

        if item["id"] in seen:
            continue

        seen.add(item["id"])
        items.append(item)

    return items


def fetch_all():
    all_items = []
    errors = []

    for category, page_url in SOURCE_URLS.items():
        try:
            items = fetch_category(category, page_url)
            all_items.extend(items)

            print(
                f"[MM2] {category}: загружено {len(items)}"
            )

        except Exception as error:
            errors.append(f"{category}: {error}")
            print(f"[MM2] Ошибка {category}: {error}")

    if not all_items:
        raise RuntimeError(
            "Не удалось получить карточки. "
            + " | ".join(errors)
        )

    all_items.sort(
        key=lambda item: (
            item["value"] is None,
            -(item["value"] or 0),
            item["name"].casefold()
        )
    )

    return all_items, errors


def refresh_worker():
    try:
        with lock:
            status.update(
                running=True,
                progress=10,
                message="Загружаем каталог"
            )

        items, errors = fetch_all()

        with lock:
            status.update(
                progress=85,
                message="Сохраняем каталог"
            )

            cache.update({
                "items": items,
                "updated": datetime.now(
                    timezone.utc
                ).isoformat(timespec="seconds"),
                "source": SOURCE_NAME
            })

        save_cache()

        message = f"Загружено предметов: {len(items)}"

        if errors:
            message += ". Некоторые разделы не загрузились."

        with lock:
            status.update(
                running=False,
                progress=100,
                message=message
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
