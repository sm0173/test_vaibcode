"""
personalization.py — Задача 2: автоматическая персонализация через Groq API

Что делает:
1. Читает базу компаний из Google Sheets (или CSV)
2. Для каждой компании скачивает главную страницу сайта
3. Отправляет текст в Groq (Llama 3.3 70B) — модель пишет 1-2 персональных предложения
4. Записывает результат в столбец "Персонализация" обратно в Sheets/CSV

Запуск:
    python personalization.py                     # из Google Sheets
    python personalization.py --source csv        # из CSV файла

Перед запуском:
- Получи бесплатный ключ Groq: https://console.groq.com (без карты)
- Добавь в .env: GROQ_API_KEY=твой_ключ
"""

import sys
import os
import re
import time
import argparse
from urllib.parse import urlparse

sys.stdout.reconfigure(encoding="utf-8")

import pandas as pd
import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from tqdm import tqdm
from groq import Groq
import gspread
from google.oauth2.service_account import Credentials

load_dotenv()

# ── Настройки ────────────────────────────────────────────────────────────────

GROQ_API_KEY = os.getenv("GROQ_API_KEY")
SPREADSHEET_ID = os.getenv("SPREADSHEET_ID")
SERVICE_ACCOUNT_FILE = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "service_account.json")

SHEET_NAME = "База"

# Llama 3.3 70B — умная модель, бесплатно на Groq (14 400 req/day, 30 req/min)
GROQ_MODEL = "llama-3.3-70b-versatile"

# Задержка между запросами к Groq (переопределяется флагом --api-delay)
API_DELAY = 3.2
REQUEST_DELAY = 1.0
REQUEST_TIMEOUT = 10

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
}

# Максимум символов с сайта — отправляем в LLM
MAX_SITE_TEXT_CHARS = 3000

# Пути к файлам по умолчанию
DEFAULT_CSV_INPUT = "../data/companies_with_emails.csv"
DEFAULT_CSV_OUTPUT = "../data/companies_enriched.csv"


# ── Промпт ───────────────────────────────────────────────────────────────────

PERSONALIZATION_PROMPT = """Ты — B2B-копирайтер, специализируешься на холодных email-рассылках.

Тебе дана информация с сайта компании. Твоя задача — написать 1-2 предложения персонализации для первого холодного письма.

Требования:
- Факт должен быть конкретным: продукт, услуга, клиенты, масштаб, кейс, рынок, специализация
- Не выдумывать то, чего нет на сайте
- Не начинать с "Я вижу, что...", "Мы заметили...", "Изучив ваш сайт..."
- Тон: деловой, конкретный, без пафоса и клише
- Длина: 1-2 предложения, не больше 30 слов
- Язык: русский

Название компании: {company_name}
Сайт: {website}

Текст с сайта:
{site_text}

Напиши только сам текст персонализации, без кавычек и пояснений."""


# ── Вспомогательные функции ───────────────────────────────────────────────────

def normalize_url(url: str) -> str:
    url = url.strip()
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    return url


def is_plausible_website(url: str) -> bool:
    if not url or str(url).strip().lower() in ("", "nan", "none"):
        return False
    try:
        p = urlparse(normalize_url(str(url).strip()))
        host = (p.netloc or "").split("@")[-1].split(":")[0].lower()
        return bool(host) and host != "localhost" and "." in host
    except Exception:
        return False


def fetch_site_text(website: str) -> str:
    """Скачивает главную страницу и возвращает очищенный текст."""
    if not is_plausible_website(website):
        return ""

    url = normalize_url(website)

    try:
        resp = requests.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        html = resp.text
    except requests.RequestException:
        # Пробуем http://
        try:
            resp = requests.get(
                url.replace("https://", "http://"),
                headers=HEADERS,
                timeout=REQUEST_TIMEOUT,
            )
            resp.raise_for_status()
            html = resp.text
        except requests.RequestException:
            return ""

    soup = BeautifulSoup(html, "lxml")

    # Удаляем шум: скрипты, стили, навигация, футер
    for tag in soup(["script", "style", "noscript", "nav", "footer", "header"]):
        tag.decompose()

    text = soup.get_text(separator=" ", strip=True)

    # Чистим множественные пробелы и переносы строк
    text = re.sub(r"\s+", " ", text).strip()

    return text[:MAX_SITE_TEXT_CHARS]


def generate_personalization(client: Groq, company_name: str, website: str, site_text: str) -> str:
    """
    Отправляет запрос в Groq (Llama 3.3 70B) и получает персонализацию.
    Возвращает пустую строку при ошибке.
    """
    if not site_text:
        return ""

    prompt = PERSONALIZATION_PROMPT.format(
        company_name=company_name,
        website=website,
        site_text=site_text,
    )

    # Retry с экспоненциальной задержкой при rate limit
    for attempt in range(3):
        try:
            response = client.chat.completions.create(
                model=GROQ_MODEL,
                messages=[{"role": "user", "content": prompt}],
                max_tokens=100,
                temperature=0.3,
            )
            return response.choices[0].message.content.strip()
        except Exception as e:
            err_str = str(e)
            if "429" in err_str or "rate_limit" in err_str.lower():
                wait = 30 * (attempt + 1)
                print(f"  [wait] Rate limit, жду {wait}с...")
                time.sleep(wait)
            else:
                print(f"  [error] Groq API для {company_name}: {e}")
                return ""
    return ""


# ── Google Sheets ─────────────────────────────────────────────────────────────

def connect_to_sheets() -> gspread.Spreadsheet | None:
    if not SPREADSHEET_ID or not os.path.exists(SERVICE_ACCOUNT_FILE):
        return None

    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    creds = Credentials.from_service_account_file(SERVICE_ACCOUNT_FILE, scopes=scopes)
    client = gspread.authorize(creds)
    return client.open_by_key(SPREADSHEET_ID)


def load_from_sheets(spreadsheet: gspread.Spreadsheet) -> pd.DataFrame:
    sheet = spreadsheet.worksheet(SHEET_NAME)
    records = sheet.get_all_records()
    return pd.DataFrame(records)


def save_to_sheets(spreadsheet: gspread.Spreadsheet, df: pd.DataFrame) -> None:
    try:
        sheet = spreadsheet.worksheet(SHEET_NAME)
    except gspread.WorksheetNotFound:
        sheet = spreadsheet.add_worksheet(title=SHEET_NAME, rows=500, cols=20)
    data = [df.columns.tolist()] + df.fillna("").astype(str).values.tolist()
    sheet.clear()
    sheet.update(range_name="A1", values=data, value_input_option="USER_ENTERED")
    print(f"✅ Обновлено в Google Sheets: {len(df)} строк")


# ── Основная логика ───────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Автоматическая персонализация через Groq")
    parser.add_argument(
        "--source",
        choices=["sheets", "csv"],
        default="sheets",
        help="Источник данных: sheets (Google Sheets) или csv (default: sheets)",
    )
    parser.add_argument(
        "--input",
        default=DEFAULT_CSV_INPUT,
        help=f"Путь к CSV (только при --source csv, default: {DEFAULT_CSV_INPUT})",
    )
    parser.add_argument(
        "--output",
        default=DEFAULT_CSV_OUTPUT,
        help=f"Куда сохранить результат в CSV (default: {DEFAULT_CSV_OUTPUT})",
    )
    parser.add_argument(
        "--api-delay",
        type=float,
        default=API_DELAY,
        help=f"Пауза между запросами к Groq, сек (default: {API_DELAY})",
    )
    parser.add_argument(
        "--no-push-sheets",
        action="store_true",
        help="Не выгружать результат в Google Sheets после сохранения CSV",
    )
    args = parser.parse_args()
    api_delay = args.api_delay

    # Проверяем API-ключ
    if not GROQ_API_KEY:
        raise ValueError(
            "[ERROR] Не задан GROQ_API_KEY в .env файле.\n"
            "Получи бесплатный ключ на: https://console.groq.com"
        )

    # Инициализируем Groq
    client = Groq(api_key=GROQ_API_KEY)
    print(f"[AI] Используем модель: {GROQ_MODEL} (Groq)")

    # Загружаем данные
    spreadsheet = None
    if args.source == "sheets":
        spreadsheet = connect_to_sheets()
        if spreadsheet:
            print(f"📊 Загружаем из Google Sheets (ID: {SPREADSHEET_ID})")
            df = load_from_sheets(spreadsheet)
        else:
            print("⚠️  Google Sheets недоступен, читаем из CSV")
            df = pd.read_csv(args.input)
    else:
        print(f"📂 Читаем из CSV: {args.input}")
        df = pd.read_csv(args.input)

    # Проверяем обязательные столбцы
    required = {"Название", "Сайт"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"Отсутствуют столбцы: {missing}. Есть: {list(df.columns)}")

    # Добавляем столбец если нет
    if "Персонализация" not in df.columns:
        df["Персонализация"] = ""

    # Обрабатываем только строки без персонализации
    df["Персонализация"] = df["Персонализация"].fillna("").astype(str)
    needs_processing = df[df["Персонализация"].str.strip() == ""]

    print(
        f"\n📋 Всего строк: {len(df)} | "
        f"Нужна персонализация: {len(needs_processing)} | "
        f"Уже готово: {len(df) - len(needs_processing)}\n"
    )

    if needs_processing.empty:
        print("✅ Все строки уже имеют персонализацию.")
        df.to_csv(args.output, index=False, encoding="utf-8-sig")
        if not args.no_push_sheets:
            sh = connect_to_sheets()
            if sh:
                save_to_sheets(sh, df)
        return

    # Предупреждение о лимите бесплатного тарифа
    estimated_minutes = len(needs_processing) * api_delay / 60
    print(
        f"⏱️  Ожидаемое время: ~{estimated_minutes:.1f} мин "
        f"({api_delay}с задержка между запросами, Groq free tier)\n"
    )

    success_count = 0

    for idx, row in tqdm(
        needs_processing.iterrows(),
        total=len(needs_processing),
        desc="Генерируем персонализацию",
    ):
        company_name = str(row.get("Название", "")).strip()
        website = str(row.get("Сайт", "")).strip()

        if not website or website == "nan":
            continue

        # Шаг 1: скрейпим сайт
        site_text = fetch_site_text(website)
        time.sleep(REQUEST_DELAY)

        if not site_text:
            print(f"  ⚠️  Не удалось загрузить сайт: {website}")
            continue

        # Шаг 2: генерируем персонализацию через Groq
        personalization = generate_personalization(client, company_name, website, site_text)

        if personalization:
            df.at[idx, "Персонализация"] = personalization
            success_count += 1

        time.sleep(api_delay)

    print(f"\n✅ Персонализация добавлена: {success_count} из {len(needs_processing)}")

    # Сохраняем результат
    df.to_csv(args.output, index=False, encoding="utf-8-sig")
    print(f"💾 Сохранено в CSV: {args.output}")

    if not args.no_push_sheets:
        sh = connect_to_sheets()
        if sh:
            save_to_sheets(sh, df)


if __name__ == "__main__":
    main()
