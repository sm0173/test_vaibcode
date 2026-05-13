"""
scrape_2gis.py — Задача 1: сбор B2B-компаний через 2GIS API

Использует публичный API 2GIS (ключ demo — без регистрации).
Ищет IT-компании, агентства, B2B-сервисы в крупных городах России.
Извлекает название, сайт и адрес для каждой компании.

Запуск:
    python scrape_2gis.py
    python scrape_2gis.py --count 80 --output ../data/companies.csv
"""

import sys
import time
import argparse
import os
import re
from urllib.parse import urlparse

# Фикс для Windows: PowerShell по умолчанию использует CP1251, не поддерживает эмодзи
sys.stdout.reconfigure(encoding="utf-8")

import requests
import pandas as pd
from tqdm import tqdm
from dotenv import load_dotenv
import gspread
from google.oauth2.service_account import Credentials

load_dotenv()

# ── Настройки ────────────────────────────────────────────────────────────────

SPREADSHEET_ID = os.getenv("SPREADSHEET_ID")
SERVICE_ACCOUNT_FILE = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "service_account.json")
SHEET_NAME = "База"

# 2GIS API — demo ключ работает без регистрации (ограничение ~10 запросов/сек)
GISAPI_KEY = "demo"
GISAPI_BASE = "https://catalog.api.2gis.com/3.0/items"

# Регионы 2GIS: 1=Москва, 2=СПб, 15=Новосибирск, 4=Екатеринбург, 5=Нижний Новгород,
# 8=Казань, 11=Уфа, 12=Самара, 16=Омск, 6=Ростов-на-Дону
REGIONS = [1, 2, 15, 4, 5, 8, 11, 12, 16, 6]

# Поисковые запросы — нацелены на B2B-компании с отделом продаж
SEARCH_QUERIES = [
    # IT и разработка
    "IT агентство",
    "разработка программного обеспечения",
    "веб-разработка студия",
    "мобильная разработка приложений",
    "аутсорсинг IT решения",
    "интеграция программных систем",
    # Маркетинг и лиды
    "digital агентство маркетинг",
    "интернет-маркетинг B2B",
    "SEO продвижение агентство",
    "контекстная реклама агентство",
    "маркетинговое агентство B2B",
    "performance маркетинг",
    # Автоматизация и CRM
    "CRM система продажи",
    "автоматизация бизнеса 1С",
    "ERP внедрение",
    "бизнес-решения автоматизация",
    "внедрение Битрикс",
    # Консалтинг и аналитика
    "консалтинг бизнес",
    "бизнес-аналитика данные",
    "управленческий консалтинг",
    # Облако и безопасность
    "облачные решения бизнес",
    "информационная безопасность компания",
    "хостинг серверы бизнес",
    # Продажи и лидогенерация
    "колл-центр аутсорсинг",
    "лидогенерация продажи",
    "телемаркетинг агентство",
]

REQUEST_DELAY = 0.8
REQUEST_TIMEOUT = 12

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    )
}


# ── Вспомогательные функции ──────────────────────────────────────────────────

def extract_real_url(redirect_url: str) -> str:
    """
    2GIS возвращает сайты в формате redirect:
    http://link.2gis.ru/...?http://actualsite.com

    Извлекаем реальный URL после последнего '?'.
    """
    if not redirect_url:
        return ""
    # Если это обычный URL (не redirect) — возвращаем как есть
    if "link.2gis.ru" not in redirect_url:
        return redirect_url.strip()
    # Достаём реальный адрес из параметра
    parts = redirect_url.rsplit("?", 1)
    if len(parts) == 2 and parts[1].startswith("http"):
        return parts[1].strip()
    return ""


def extract_website_from_item(item: dict) -> str:
    """Ищет сайт компании в полях contact_groups и links."""
    # Вариант 1: contact_groups
    for group in item.get("contact_groups", []):
        for contact in group.get("contacts", []):
            if contact.get("type") == "website":
                url = contact.get("value", "")
                real = extract_real_url(url)
                if real:
                    return real

    # Вариант 2: links (может быть как list[dict], так и list[str])
    for link in item.get("links", []):
        if isinstance(link, dict):
            url = link.get("url", "")
        elif isinstance(link, str):
            url = link
        else:
            continue
        real = extract_real_url(url)
        if real:
            return real

    return ""


def normalize_website(url: str) -> str:
    """Добавляет схему если её нет, убирает trailing slash."""
    url = url.strip()
    if not url:
        return ""
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    return url.rstrip("/")


def is_plausible_website(url: str) -> bool:
    """Отсекаем мусорные URL из 2GIS (без нормального домена)."""
    if not url or str(url).strip().lower() in ("", "nan"):
        return False
    try:
        p = urlparse(normalize_website(str(url).strip()))
        host = (p.netloc or "").split("@")[-1].split(":")[0].lower()
        return bool(host) and host != "localhost" and "." in host
    except Exception:
        return False


def fetch_companies(query: str, region_id: int, page: int = 1) -> list[dict]:
    """Один запрос к 2GIS API. Возвращает список компаний."""
    params = {
        "q": query,
        "region_id": region_id,
        "page_size": 50,
        "page": page,
        "key": GISAPI_KEY,
        "fields": "items.contact_groups,items.org,items.links,items.address",
        "type": "branch",  # только физические отделения / компании
    }
    try:
        resp = requests.get(
            GISAPI_BASE,
            params=params,
            headers=HEADERS,
            timeout=REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        data = resp.json()
        return data.get("result", {}).get("items", [])
    except (requests.RequestException, ValueError):
        return []


# ── Основной сбор ────────────────────────────────────────────────────────────

def collect_companies(target_count: int) -> list[dict]:
    """Собирает компании по всем запросам и регионам."""
    seen_names = set()
    companies = []

    with tqdm(total=target_count, desc="Собираем компании") as pbar:
        for query in SEARCH_QUERIES:
            if len(companies) >= target_count:
                break

            for region_id in REGIONS:
                if len(companies) >= target_count:
                    break

                for page in range(1, 4):  # не больше 3 страниц на запрос+регион
                    if len(companies) >= target_count:
                        break

                    items = fetch_companies(query, region_id, page)
                    if not items:
                        break

                    for item in items:
                        name = item.get("name", "").strip()
                        if not name or name.lower() in seen_names:
                            continue

                        website = extract_website_from_item(item)
                        if not website:
                            continue  # без сайта бесполезно

                        website = normalize_website(website)
                        if not is_plausible_website(website):
                            continue

                        # Пропускаем личные страницы и нерелевантные ссылки
                        if any(bad in website for bad in ["2gis.ru", "vk.com", "instagram", "facebook", "t.me"]):
                            continue

                        # Адрес для справки
                        address = item.get("address_name", "")

                        seen_names.add(name.lower())
                        companies.append({
                            "Название": name,
                            "Сайт": website,
                            "Адрес": address,
                            "Имя ЛПР": "",
                            "Должность": "",
                            "Email": "",
                            "Источник": "2gis",
                            "Персонализация": "",
                        })
                        pbar.update(1)

                        if len(companies) >= target_count:
                            break

                    time.sleep(REQUEST_DELAY)

    return companies


# ── Google Sheets ─────────────────────────────────────────────────────────────

def connect_to_sheets():
    if not SPREADSHEET_ID or not os.path.exists(SERVICE_ACCOUNT_FILE):
        print("⚠️  Google Sheets не настроен — сохраняем только в CSV")
        return None

    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    creds = Credentials.from_service_account_file(SERVICE_ACCOUNT_FILE, scopes=scopes)
    client = gspread.authorize(creds)
    return client.open_by_key(SPREADSHEET_ID)


def write_to_sheets(spreadsheet, df: pd.DataFrame) -> None:
    try:
        sheet = spreadsheet.worksheet(SHEET_NAME)
    except gspread.WorksheetNotFound:
        sheet = spreadsheet.add_worksheet(title=SHEET_NAME, rows=500, cols=12)

    data = [df.columns.tolist()] + df.fillna("").astype(str).values.tolist()
    sheet.clear()
    sheet.update(range_name="A1", values=data, value_input_option="USER_ENTERED")
    print(f"✅ Записано в Google Sheets: {len(df)} компаний")


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Сбор B2B-компаний через 2GIS API")
    parser.add_argument("--count", type=int, default=70, help="Сколько компаний собрать (default: 70)")
    parser.add_argument("--output", default="../data/companies.csv", help="Путь к выходному CSV")
    args = parser.parse_args()

    print(f"[START] Цель: {args.count} компаний из 2GIS\n")

    companies = collect_companies(args.count)

    if not companies:
        print("[ERROR] Не удалось собрать компании. Проверь соединение с интернетом.")
        return

    df = pd.DataFrame(companies)
    df = df.drop_duplicates(subset=["Сайт"]).reset_index(drop=True)

    print(f"\n[OK] Собрано уникальных компаний: {len(df)}")

    df.to_csv(args.output, index=False, encoding="utf-8-sig")
    print(f"[SAVED] {args.output}")

    spreadsheet = connect_to_sheets()
    if spreadsheet:
        write_to_sheets(spreadsheet, df)

    print(f"\n[DONE] Следующий шаг: запусти collect_companies.py для поиска email")
    print(f"   python collect_companies.py --input {args.output}")


if __name__ == "__main__":
    main()
