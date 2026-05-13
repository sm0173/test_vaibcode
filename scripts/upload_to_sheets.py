"""
upload_to_sheets.py — залить CSV в Google Таблицу через API (gspread).

Нужно в .env:
  SPREADSHEET_ID=...
  GOOGLE_SERVICE_ACCOUNT_JSON=путь_к_json_сервисного_аккаунта

Таблица должна быть расшарена на email из JSON (client_email) с правом редактора.

Запуск из папки scripts:
  python upload_to_sheets.py
  python upload_to_sheets.py --input ../data/companies_enriched.csv
  python upload_to_sheets.py --sheet "База" --emails-md ../email_sequence.md
"""

from __future__ import annotations

import argparse
import os
import sys

sys.stdout.reconfigure(encoding="utf-8")

import pandas as pd
from dotenv import load_dotenv
import gspread
from google.oauth2.service_account import Credentials

load_dotenv()

SPREADSHEET_ID = os.getenv("SPREADSHEET_ID")
SERVICE_ACCOUNT_FILE = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "service_account.json")


def connect():
    if not SPREADSHEET_ID:
        raise SystemExit("[ERROR] В .env не задан SPREADSHEET_ID")
    if not os.path.isfile(SERVICE_ACCOUNT_FILE):
        raise SystemExit(f"[ERROR] Нет файла сервисного аккаунта: {SERVICE_ACCOUNT_FILE}")

    scopes = [
        "https://www.googleapis.com/auth/spreadsheets",
        "https://www.googleapis.com/auth/drive",
    ]
    creds = Credentials.from_service_account_file(SERVICE_ACCOUNT_FILE, scopes=scopes)
    client = gspread.authorize(creds)
    return client.open_by_key(SPREADSHEET_ID)


def ensure_worksheet(spreadsheet: gspread.Spreadsheet, title: str, rows: int, cols: int):
    try:
        return spreadsheet.worksheet(title)
    except gspread.WorksheetNotFound:
        return spreadsheet.add_worksheet(title=title, rows=rows, cols=cols)


def upload_dataframe(spreadsheet: gspread.Spreadsheet, df: pd.DataFrame, sheet_name: str) -> None:
    sheet = ensure_worksheet(spreadsheet, sheet_name, rows=max(len(df) + 10, 500), cols=max(len(df.columns) + 2, 20))
    data = [df.columns.tolist()] + df.fillna("").astype(str).values.tolist()
    sheet.clear()
    sheet.update(range_name="A1", values=data, value_input_option="USER_ENTERED")
    print(f"[OK] Лист «{sheet_name}»: записано строк {len(df)}, столбцов {len(df.columns)}")


def upload_markdown_lines(spreadsheet: gspread.Spreadsheet, md_path: str, sheet_name: str) -> None:
    if not os.path.isfile(md_path):
        raise SystemExit(f"[ERROR] Нет файла: {md_path}")
    with open(md_path, encoding="utf-8") as f:
        lines = f.read().splitlines()
    sheet = ensure_worksheet(spreadsheet, sheet_name, rows=max(len(lines) + 10, 200), cols=2)
    rows = [[ln] for ln in lines]
    sheet.clear()
    sheet.update(
        range_name="A1",
        values=[["Текст (из markdown)"]] + rows,
        value_input_option="USER_ENTERED",
    )
    print(f"[OK] Лист «{sheet_name}»: загружено {len(lines)} строк из {md_path}")


def main():
    parser = argparse.ArgumentParser(description="CSV -> Google Sheets через gspread")
    parser.add_argument(
        "--input",
        default="../data/companies_enriched.csv",
        help="Путь к CSV (default: ../data/companies_enriched.csv)",
    )
    parser.add_argument(
        "--sheet",
        default="База",
        help="Имя листа для таблицы компаний (default: База)",
    )
    parser.add_argument(
        "--emails-md",
        default="",
        help="Опционально: путь к email_sequence.md — создаст/обновит второй лист",
    )
    parser.add_argument(
        "--emails-sheet",
        default="Цепочка писем",
        help="Имя листа для markdown цепочки (default: Цепочка писем)",
    )
    args = parser.parse_args()

    if not os.path.isfile(args.input):
        raise SystemExit(f"[ERROR] Нет CSV: {args.input}")

    df = pd.read_csv(args.input)
    print(f"[INFO] Прочитано строк: {len(df)}, столбцов: {len(df.columns)}")

    sh = connect()
    print(f"[INFO] Таблица: {sh.title}")

    upload_dataframe(sh, df, args.sheet)

    if args.emails_md.strip():
        upload_markdown_lines(sh, args.emails_md.strip(), args.emails_sheet)

    print("[DONE] Ссылка на таблицу: https://docs.google.com/spreadsheets/d/" + SPREADSHEET_ID + "/edit")


if __name__ == "__main__":
    main()
