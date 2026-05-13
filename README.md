# Тестовое: вайбкодер-аутричер (Polza Agency)

Папка с артефактами тестового задания: скрипты, цепочка писем, инструкции.

## Быстрый старт

1. Установи зависимости:
   ```bash
   cd scripts
   pip install -r requirements.txt
   ```
2. Скопируй `scripts/.env.example` → `scripts/.env` и заполни:
   - `GROQ_API_KEY` — [console.groq.com](https://console.groq.com) (бесплатно)
   - `SPREADSHEET_ID` — ID Google Таблицы
   - `GOOGLE_SERVICE_ACCOUNT_JSON` — путь к JSON сервисного аккаунта; таблицу расшарь на `client_email` из этого файла с правом **Редактор**
3. Сбор компаний из 2GIS (демо-ключ API):
   ```bash
   python scrape_2gis.py --count 120 --output ../data/companies.csv
   ```
4. Поиск email на сайтах:
   ```bash
   python collect_companies.py --input ../data/companies.csv --output ../data/companies_with_emails.csv
   ```
5. Персонализация (Groq) + выгрузка в Google Sheets (если настроен `.env`):
   ```bash
   python personalization.py --source csv --input ../data/companies_with_emails.csv --output ../data/companies_enriched.csv
   ```
6. **Один прогон «досдать»:** бэкап, чистка URL, добор email и персонализации, заливка в Sheets и цепочка писем:
   ```bash
   python finish_submission.py
   ```
   Если парсинг email и Groq уже делали — **только залить таблицу** (без повторного парсинга):
   ```bash
   python finish_submission.py --only-upload
   ```
   Либо точечно: `--skip-collect`, `--skip-personalization`, `--skip-sanitize`, `--no-backup`.
7. Только залить уже готовый CSV в таблицу:
   ```bash
   python upload_to_sheets.py --input ../data/companies_enriched.csv --emails-md ../email_sequence.md
   ```

## Файлы

| Файл | Назначение |
|------|------------|
| `email_sequence.md` | 3 письма для задания |
| `data/companies_enriched.csv` | Итоговая база (после пайплайна) |
| `scripts/scrape_2gis.py` | Сбор компаний через 2GIS |
| `scripts/collect_companies.py` | Парсинг email с сайтов |
| `scripts/personalization.py` | Персонализация через Groq |
| `scripts/upload_to_sheets.py` | Загрузка в Google Sheets |
| `scripts/finish_submission.py` | Авто-добор + заливка |
| `vibe_stack.txt` | Текст для отправки вместе с заданием |

## GitHub для сдачи

Создай **новый публичный** репозиторий, залей содержимое папки `scripts/` + этот `README.md` + `email_sequence.md` (без `.env`, без `*.json`, без `data/*.csv` — см. `.gitignore`).

## Безопасность

Если ключи попадали в чаты или скриншоты — **отзови** старые ключи в Groq / Google Cloud и выпусти новые.
