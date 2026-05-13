"""
finish_submission.py — один прогон до сдачи:

1) Бэкап companies_enriched.csv
2) Очистка заведомо битых URL в колонке «Сайт»
3) Добор email (collect_companies.py) по пустым строкам
4) Добор персонализации (personalization.py, Groq), без дублирующей выгрузки в Sheets
5) Загрузка в Google Sheets + лист с цепочкой писем (upload_to_sheets.py)

Запуск из папки scripts:
  python finish_submission.py

Требуется .env с GROQ_API_KEY, SPREADSHEET_ID, GOOGLE_SERVICE_ACCOUNT_JSON.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

import pandas as pd

SCRIPTS = Path(__file__).resolve().parent
ROOT = SCRIPTS.parent
DATA = ROOT / "data"
CSV_ENRICHED = DATA / "companies_enriched.csv"
EMAIL_MD = ROOT / "email_sequence.md"
PY = sys.executable
CSV_REL = "../data/companies_enriched.csv"
EMAIL_REL = "../email_sequence.md"


def _normalize_url(url: str) -> str:
    u = str(url).strip()
    if not u or u.lower() == "nan":
        return ""
    if not u.startswith(("http://", "https://")):
        u = "https://" + u
    return u


def _is_plausible_site(url: str) -> bool:
    if not url or str(url).strip().lower() in ("", "nan", "none"):
        return False
    try:
        p = urlparse(_normalize_url(str(url).strip()))
        host = (p.netloc or "").split("@")[-1].split(":")[0].lower()
        return bool(host) and host != "localhost" and "." in host
    except Exception:
        return False


def sanitize_sites() -> None:
    if not CSV_ENRICHED.is_file():
        print(f"[skip] Нет файла {CSV_ENRICHED}")
        return
    df = pd.read_csv(CSV_ENRICHED)
    if "Сайт" not in df.columns:
        return
    bad = 0
    for i in df.index:
        s = df.at[i, "Сайт"]
        if pd.isna(s) or str(s).strip() == "":
            continue
        if not _is_plausible_site(str(s)):
            df.at[i, "Сайт"] = ""
            bad += 1
    if bad:
        print(f"[sanitize] Очищено битых URL: {bad}")
    df.to_csv(CSV_ENRICHED, index=False, encoding="utf-8-sig")


def run(cmd: list[str]) -> None:
    print("[run]", " ".join(cmd))
    subprocess.check_call(cmd, cwd=str(SCRIPTS))


def main() -> None:
    if not CSV_ENRICHED.is_file():
        raise SystemExit(f"[ERROR] Сначала нужен {CSV_ENRICHED}")

    backup = DATA / "companies_enriched.backup.csv"
    shutil.copy2(CSV_ENRICHED, backup)
    print(f"[backup] {backup}")

    sanitize_sites()

CSV_REL = "../data/companies_enriched.csv"
EMAIL_REL = "../email_sequence.md"


def main() -> None:
    if not CSV_ENRICHED.is_file():
        raise SystemExit(f"[ERROR] Сначала нужен {CSV_ENRICHED}")

    backup = DATA / "companies_enriched.backup.csv"
    shutil.copy2(CSV_ENRICHED, backup)
    print(f"[backup] {backup}")

    sanitize_sites()

    run(
        [
            PY,
            str(SCRIPTS / "collect_companies.py"),
            "--input",
            CSV_REL,
            "--output",
            CSV_REL,
            "--no-push-sheets",
        ]
    )

    run(
        [
            PY,
            str(SCRIPTS / "personalization.py"),
            "--source",
            "csv",
            "--input",
            CSV_REL,
            "--output",
            CSV_REL,
            "--api-delay",
            "3.5",
            "--no-push-sheets",
        ]
    )

    cmd_upload = [
        PY,
        str(SCRIPTS / "upload_to_sheets.py"),
        "--input",
        CSV_REL,
    ]
    if EMAIL_MD.is_file():
        cmd_upload += ["--emails-md", EMAIL_REL]
    run(cmd_upload)

    print("\n[DONE] Проверь таблицу и при необходимости добей вручную пустые Email / Персонализация.")


if __name__ == "__main__":
    main()
