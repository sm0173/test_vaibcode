"""
finish_submission.py — один прогон до сдачи:

1) Бэкап companies_enriched.csv (можно отключить)
2) Очистка заведомо битых URL в колонке «Сайт» (можно пропустить)
3) Добор email — collect_companies.py (можно пропустить: --skip-collect)
4) Добор персонализации — personalization.py (можно пропустить: --skip-personalization)
5) Загрузка в Google Sheets + цепочка писем — upload_to_sheets.py

Запуск из папки scripts:
  python finish_submission.py                    # всё подряд
  python finish_submission.py --only-upload    # только залить CSV в таблицу (без парсинга)
  python finish_submission.py --skip-collect   # без повторного поиска email
  python finish_submission.py --skip-collect --skip-personalization --no-backup

Требуется .env: для шагов 3–4 — GROQ_API_KEY; для шага 5 — SPREADSHEET_ID + JSON сервисного аккаунта.
"""

from __future__ import annotations

import argparse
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
    parser = argparse.ArgumentParser(description="Пайплайн: sanitize → email → persona → Sheets")
    parser.add_argument(
        "--only-upload",
        action="store_true",
        help="Только upload_to_sheets (без бэкапа, sanitize, collect, personalization)",
    )
    parser.add_argument("--skip-collect", action="store_true", help="Не запускать поиск email на сайтах")
    parser.add_argument(
        "--skip-personalization",
        action="store_true",
        help="Не запускать персонализацию через Groq",
    )
    parser.add_argument("--skip-sanitize", action="store_true", help="Не чистить битые URL в CSV")
    parser.add_argument("--no-backup", action="store_true", help="Не делать копию companies_enriched.backup.csv")
    args = parser.parse_args()

    if not CSV_ENRICHED.is_file():
        raise SystemExit(f"[ERROR] Сначала нужен {CSV_ENRICHED}")

    if args.only_upload:
        print("[mode] only-upload — парсинг и LLM не запускаются")
    else:
        if not args.no_backup:
            backup = DATA / "companies_enriched.backup.csv"
            shutil.copy2(CSV_ENRICHED, backup)
            print(f"[backup] {backup}")

        if not args.skip_sanitize:
            sanitize_sites()
        else:
            print("[skip] sanitize URL")

        if not args.skip_collect:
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
        else:
            print("[skip] collect_companies (поиск email)")

        if not args.skip_personalization:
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
        else:
            print("[skip] personalization (Groq)")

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
