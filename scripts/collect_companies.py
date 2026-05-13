"""
collect_companies.py — Задача 1: поиск email-адресов на сайтах компаний

Что делает:
1. Читает CSV с компаниями (экспорт из Apollo.io или другого источника)
2. Для каждой компании без email обходит её сайт и ищет email через regex
3. Записывает результат в Google Sheets

Запуск:
    python collect_companies.py --input ../data/companies.csv

Перед запуском:
- Скопируй .env.example → .env и заполни ключи
- Положи service_account.json рядом со скриптом
"""

import sys
import re
import time
import argparse
import os
from urllib.parse import urlparse

sys.stdout.reconfigure(encoding="utf-8")

import pandas as pd
import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from tqdm import tqdm
import gspread
from google.oauth2.service_account import Credentials

load_dotenv()

# ── Настройки ────────────────────────────────────────────────────────────────

SPREADSHEET_ID = os.getenv("SPREADSHEET_ID")
SERVICE_ACCOUNT_FILE = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "service_account.json")

# Лист в Google Sheets куда писать данные
SHEET_NAME = "База"

# Задержка между запросами (секунды) — чтобы не попасть под блокировку
REQUEST_DELAY = 1.5

# Таймаут HTTP-запроса
REQUEST_TIMEOUT = 10

# Заголовки браузера — без них многие сайты возвращают 403
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
}

# Regex для поиска email (исключает картинки, иконки и типичный мусор)
EMAIL_REGEX = re.compile(
    r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}",
    re.IGNORECASE,
)

# Email-паттерны которые стоит игнорировать (заглушки, примеры)
IGNORE_EMAILS = {
    "example.com", "yourdomain.com", "domain.com",
    "email.com", "mail.com", "sentry.io", "wixpress.com",
}


# ── Функции ──────────────────────────────────────────────────────────────────

def normalize_url(url: str) -> str:
    """Добавляет https:// если схемы нет."""
    url = url.strip()
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    return url


def is_plausible_website(url: str) -> bool:
    """Отсекаем мусор вроде https://nearest_metro (нет домена второго уровня)."""
    if not url or str(url).strip().lower() in ("", "nan", "none"):
        return False
    try:
        p = urlparse(normalize_url(str(url).strip()))
        host = (p.netloc or "").split("@")[-1].split(":")[0].lower()
        if not host or host == "localhost":
            return False
        return "." in host
    except Exception:
        return False


def fetch_page(url: str) -> str | None:
    """Загружает страницу и возвращает HTML-текст. None при ошибке."""
    try:
        resp = requests.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        return resp.text
    except requests.RequestException:
        # Пробуем http:// если https не сработал
        if url.startswith("https://"):
            try:
                resp = requests.get(
                    url.replace("https://", "http://"),
                    headers=HEADERS,
                    timeout=REQUEST_TIMEOUT,
                )
                resp.raise_for_status()
                return resp.text
            except requests.RequestException:
                return None
        return None


def extract_emails_from_html(html: str, domain: str) -> list[str]:
    """Ищет email в HTML. Приоритет — email на том же домене, потом остальные."""
    soup = BeautifulSoup(html, "lxml")

    # Убираем скрипты и стили — там часто мусор
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()

    text = soup.get_text(separator=" ")
    found = list(EMAIL_REGEX.findall(text))

    # mailto: в ссылках (часто единственный «живой» контакт)
    for a in soup.find_all("a", href=True):
        href = (a.get("href") or "").strip()
        if href.lower().startswith("mailto:"):
            addr = href[7:].split("?")[0].strip()
            m = EMAIL_REGEX.search(addr)
            if m:
                em = m.group(0)
                if em not in found:
                    found.append(em)

    # Фильтруем мусор
    clean = []
    for email in found:
        email_domain = email.split("@")[-1].lower()
        if any(bad in email_domain for bad in IGNORE_EMAILS):
            continue
        if email not in clean:
            clean.append(email)

    # Сначала email того же домена — они надёжнее
    same_domain = [e for e in clean if domain in e.lower()]
    other = [e for e in clean if domain not in e.lower()]

    return same_domain + other


def find_email_for_company(website: str) -> str:
    """
    Ищет email компании на её сайте.
    Проверяет главную страницу и страницы /contacts, /contact, /about.
    """
    if not is_plausible_website(website):
        return ""

    url = normalize_url(website)

    # Определяем домен для приоритизации email
    try:
        domain = url.split("//")[1].split("/")[0].replace("www.", "")
    except IndexError:
        domain = ""

    # Страницы для проверки — сначала главная, потом типичные страницы контактов
    pages_to_check = [
        url,
        url.rstrip("/") + "/contacts",
        url.rstrip("/") + "/contact",
        url.rstrip("/") + "/contact-us",
        url.rstrip("/") + "/about",
        url.rstrip("/") + "/about-us",
        url.rstrip("/") + "/kontakty",  # транслит
        url.rstrip("/") + "/kontakt",
        url.rstrip("/") + "/o-nas",
        url.rstrip("/") + "/komanda",
    ]

    for page_url in pages_to_check:
        html = fetch_page(page_url)
        if html:
            emails = extract_emails_from_html(html, domain)
            if emails:
                return emails[0]  # берём первый (самый релевантный)
        time.sleep(0.3)

    return ""


def connect_to_sheets() -> gspread.Spreadsheet | None:
    """Подключается к Google Sheets. Возвращает None если не настроено."""
    if not SPREADSHEET_ID or not os.path.exists(SERVICE_ACCOUNT_FILE):
        print(
            "⚠️  Google Sheets не настроен: не найден SPREADSHEET_ID или service_account.json.\n"
            "   Результаты будут сохранены только в CSV."
        )
        return None

    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    creds = Credentials.from_service_account_file(SERVICE_ACCOUNT_FILE, scopes=scopes)
    client = gspread.authorize(creds)
    return client.open_by_key(SPREADSHEET_ID)


def write_to_sheets(spreadsheet: gspread.Spreadsheet, df: pd.DataFrame) -> None:
    """Записывает DataFrame на лист 'База' в Google Sheets."""
    try:
        sheet = spreadsheet.worksheet(SHEET_NAME)
    except gspread.WorksheetNotFound:
        sheet = spreadsheet.add_worksheet(title=SHEET_NAME, rows=500, cols=10)

    # Обновляем всю таблицу целиком (заголовки + данные)
    data = [df.columns.tolist()] + df.fillna("").astype(str).values.tolist()
    sheet.clear()
    sheet.update(range_name="A1", values=data, value_input_option="USER_ENTERED")
    print(f"✅ Записано в Google Sheets: {len(df)} строк на лист '{SHEET_NAME}'")


# ── Основная логика ───────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Поиск email на сайтах компаний")
    parser.add_argument(
        "--input",
        default="../data/companies.csv",
        help="Путь к CSV с компаниями (default: ../data/companies.csv)",
    )
    parser.add_argument(
        "--output",
        default="../data/companies_with_emails.csv",
        help="Куда сохранить результат (default: ../data/companies_with_emails.csv)",
    )
    parser.add_argument(
        "--no-push-sheets",
        action="store_true",
        help="Не выгружать результат в Google Sheets",
    )
    args = parser.parse_args()

    # Читаем CSV
    print(f"📂 Читаем файл: {args.input}")
    df = pd.read_csv(args.input)

    # Ожидаемые столбцы (минимальные)
    required_cols = {"Название", "Сайт"}
    missing = required_cols - set(df.columns)
    if missing:
        raise ValueError(
            f"В CSV отсутствуют обязательные столбцы: {missing}\n"
            f"Есть столбцы: {list(df.columns)}"
        )

    # Добавляем нужные столбцы если их нет
    for col in ["Email", "Источник", "Персонализация"]:
        if col not in df.columns:
            df[col] = ""

    # Обрабатываем только компании без email
    df["Email"] = df["Email"].fillna("").astype(str)
    no_email_mask = df["Email"].str.strip() == ""
    site_ok = df["Сайт"].astype(str).map(is_plausible_website)
    companies_to_process = df[no_email_mask & df["Сайт"].notna() & site_ok]

    print(
        f"📋 Всего компаний: {len(df)} | "
        f"Без email: {len(companies_to_process)} | "
        f"Уже заполнены: {len(df) - len(companies_to_process)}"
    )

    # Ищем email для каждой компании
    found_count = 0
    for idx, row in tqdm(
        companies_to_process.iterrows(),
        total=len(companies_to_process),
        desc="Ищем email",
    ):
        website = str(row["Сайт"]).strip()
        if not website or website == "nan":
            continue

        email = find_email_for_company(website)

        if email:
            df.at[idx, "Email"] = email
            df.at[idx, "Источник"] = "парсинг сайта"
            found_count += 1

        time.sleep(REQUEST_DELAY)

    print(f"\n✅ Найдено email: {found_count} из {len(companies_to_process)}")

    # Сохраняем в CSV
    df.to_csv(args.output, index=False, encoding="utf-8-sig")
    print(f"💾 Сохранено в: {args.output}")

    # Пишем в Google Sheets если настроено
    if not args.no_push_sheets:
        spreadsheet = connect_to_sheets()
        if spreadsheet:
            write_to_sheets(spreadsheet, df)


if __name__ == "__main__":
    main()
