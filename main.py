import argparse
import ast
import logging
import smtplib
import ssl
from collections import Counter
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path

import psycopg2
import requests

from config import (
    API_URL, CLIENT, CLIENT_KEY, LOG_DIR, LOG_KEEP_DAYS, DB_CONFIG,
    EMAIL_SENDER, EMAIL_PASSWORD, EMAIL_RECIPIENT, SMTP_SERVER, SMTP_PORT,
)


CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS attempts (
    id SERIAL PRIMARY KEY,
    user_id TEXT NOT NULL,
    oauth_consumer_key TEXT,
    lis_result_sourcedid TEXT NOT NULL,
    lis_outcome_service_url TEXT NOT NULL,
    is_correct BOOLEAN,
    attempt_type TEXT NOT NULL,
    created_at TIMESTAMP NOT NULL
);
"""

INSERT_SQL = """
INSERT INTO attempts (
    user_id, oauth_consumer_key, lis_result_sourcedid,
    lis_outcome_service_url, is_correct, attempt_type, created_at
) VALUES (%s, %s, %s, %s, %s, %s, %s);
"""


def setup_logging() -> None:
    log_dir = Path(LOG_DIR)
    log_dir.mkdir(exist_ok=True)

    cutoff = datetime.now() - timedelta(days=LOG_KEEP_DAYS)
    for log_file in log_dir.glob("*.log"):
        try:
            file_date = datetime.strptime(log_file.stem, "%Y-%m-%d")
        except ValueError:
            continue
        if file_date < cutoff:
            log_file.unlink()

    log_path = log_dir / f"{datetime.now():%Y-%m-%d}.log"

    logger = logging.getLogger()
    logger.setLevel(logging.INFO)
    logger.handlers.clear()

    formatter = logging.Formatter("%(asctime)s %(levelname)s: %(message)s")

    file_handler = logging.FileHandler(log_path, encoding="utf-8")
    file_handler.setFormatter(formatter)

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)

    logger.addHandler(file_handler)
    logger.addHandler(console_handler)


def fetch_data(start: str, end: str):
    logging.info(f"Начало скачивания данных с {start} по {end}")

    params = {
        "client": CLIENT,
        "client_key": CLIENT_KEY,
        "start": start,
        "end": end,
    }

    response = requests.get(API_URL, params=params, timeout=120)

    if response.status_code != 200:
        logging.error(
            f"Ошибка доступа к API: status_code={response.status_code}, "
            f"ответ={response.text[:200]}"
        )
        return None

    data = response.json()
    logging.info(f"Скачивание завершено, получено {len(data)} записей")
    return data


def parse_passback(record, reasons: Counter):
    if not isinstance(record, dict):
        reasons["запись не словарь"] += 1
        return None

    uid = record.get("lti_user_id")

    if not isinstance(uid, str) or not uid:
        reasons["некорректный lti_user_id"] += 1
        return None

    raw = record.get("passback_params")
    if not isinstance(raw, str):
        reasons["passback_params не строка"] += 1
        return None

    try:
        pb = ast.literal_eval(raw)
    except (ValueError, SyntaxError):
        reasons["passback_params не парсится"] += 1
        return None

    if not isinstance(pb, dict):
        reasons["passback_params не словарь"] += 1
        return None

    oauth_key = pb.get("oauth_consumer_key")
    sourcedid = pb.get("lis_result_sourcedid")
    service_url = pb.get("lis_outcome_service_url")

    if not isinstance(oauth_key, str):
        reasons["oauth_consumer_key отсутствует/не строка"] += 1
        return None
    if not isinstance(sourcedid, str) or not sourcedid:
        reasons["lis_result_sourcedid отсутствует/пустой"] += 1
        return None
    if not isinstance(service_url, str) or not service_url:
        reasons["lis_outcome_service_url отсутствует/пустой"] += 1
        return None

    is_correct = record.get("is_correct")
    if is_correct is not None and not isinstance(is_correct, bool) and is_correct not in (0, 1):
        reasons["is_correct не None/bool/0/1"] += 1
        return None
    if is_correct is not None:
        is_correct = bool(is_correct)

    attempt_type = record.get("attempt_type")
    if attempt_type not in {"run", "submit"}:
        reasons["attempt_type не run/submit"] += 1
        return None

    created_at_raw = record.get("created_at")
    try:
        created_at = datetime.strptime(created_at_raw, "%Y-%m-%d %H:%M:%S.%f")
    except (TypeError, ValueError):
        reasons["created_at не парсится"] += 1
        return None

    return {
        "user_id": uid,
        "oauth_consumer_key": oauth_key,
        "lis_result_sourcedid": sourcedid,
        "lis_outcome_service_url": service_url,
        "is_correct": is_correct,
        "attempt_type": attempt_type,
        "created_at": created_at,
    }


def load_to_db(records: list[dict]) -> bool:
    if not records:
        logging.warning("Нет записей для загрузки в БД")
        return False

    logging.info(f"Начало загрузки в БД: {len(records)} записей")

    try:
        with psycopg2.connect(**DB_CONFIG) as conn:
            with conn.cursor() as cur:
                cur.execute(CREATE_TABLE_SQL)

                rows = [
                    (
                        r["user_id"],
                        r["oauth_consumer_key"],
                        r["lis_result_sourcedid"],
                        r["lis_outcome_service_url"],
                        r["is_correct"],
                        r["attempt_type"],
                        r["created_at"],
                    )
                    for r in records
                ]
                cur.executemany(INSERT_SQL, rows)

        logging.info(f"Загрузка в БД завершена, вставлено {len(records)} записей")
        return True
    except psycopg2.Error as e:
        logging.error(f"Ошибка загрузки в БД: {e}")
        return False


def send_email_report(subject: str, body: str) -> bool:
    if not (EMAIL_SENDER and EMAIL_PASSWORD and EMAIL_RECIPIENT):
        logging.warning("Email не настроен — пропуск отправки")
        return False

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = EMAIL_SENDER
    msg["To"] = EMAIL_RECIPIENT
    msg.set_content(body)

    try:
        context = ssl.create_default_context()
        with smtplib.SMTP_SSL(SMTP_SERVER, SMTP_PORT, context=context) as server:
            server.login(EMAIL_SENDER, EMAIL_PASSWORD)
            server.send_message(msg)
        logging.info(f"Email-отчёт отправлен на {EMAIL_RECIPIENT}")
        return True
    except smtplib.SMTPException as e:
        logging.error(f"Ошибка отправки email: {e}")
        return False


def _format_report(stats: dict) -> str:
    lines = [
        f"Период: {stats['period']}",
        f"Статус: {stats['status']}",
        "",
        f"Скачано записей: {stats['fetched']}",
        f"Валидных: {stats['valid']}",
        f"Загружено в БД: {stats['loaded']}",
    ]
    if stats["rejected"]:
        lines.append("")
        lines.append("Отброшено по причинам:")
        for reason, count in stats["rejected"].items():
            lines.append(f"  - {reason}: {count}")
    if stats["error"]:
        lines.append("")
        lines.append(f"Ошибка: {stats['error']}")
    return "\n".join(lines)


def default_period():
    now_utc = datetime.now(timezone.utc)
    yesterday = now_utc - timedelta(days=1)
    start = yesterday.replace(hour=0, minute=0, second=0, microsecond=0)
    end = yesterday.replace(hour=23, minute=59, second=59, microsecond=999999)
    fmt = "%Y-%m-%d %H:%M:%S.%f"
    return start.strftime(fmt), end.strftime(fmt)


def parse_date_arg(value: str, *, end_of_day: bool = False) -> str:
    fmt_full = "%Y-%m-%d %H:%M:%S.%f"
    try:
        dt = datetime.strptime(value, fmt_full)
    except ValueError:
        try:
            dt = datetime.strptime(value, "%Y-%m-%d")
        except ValueError:
            raise argparse.ArgumentTypeError(
                f"Неверный формат даты: {value!r}. Ожидается 'YYYY-MM-DD' "
                f"или 'YYYY-MM-DD HH:MM:SS.ffffff'"
            )
        if end_of_day:
            dt = dt.replace(hour=23, minute=59, second=59, microsecond=999999)
    return dt.strftime(fmt_full)


def main(start: str, end: str) -> bool:
    fmt = "%Y-%m-%d %H:%M:%S.%f"
    try:
        dt_start = datetime.strptime(start, fmt)
        dt_end = datetime.strptime(end, fmt)
    except ValueError:
        logging.error(f"Некорректный формат даты: start={start!r}, end={end!r}")
        return False

    if dt_start > dt_end:
        logging.error(f"Начало периода ({start}) позже конца ({end})")
        return False

    logging.info(f"=== Запуск скрипта за период {start} — {end} ===")

    stats = {
        "period": f"{start} — {end}",
        "fetched": 0,
        "valid": 0,
        "rejected": {},
        "loaded": 0,
        "status": "успех",
        "error": None,
    }

    data = fetch_data(start, end)
    if data is None:
        stats["status"] = "ошибка"
        stats["error"] = "не удалось получить данные из API"
        logging.error("Скрипт завершён с ошибкой: не удалось получить данные из API")
        send_email_report(f"[grader] Ошибка: API за {start} — {end}", _format_report(stats))
        return False

    stats["fetched"] = len(data)

    reasons = Counter()
    parsed = [parse_passback(r, reasons) for r in data]
    valid = [p for p in parsed if p is not None]
    stats["valid"] = len(valid)
    stats["rejected"] = dict(reasons)

    logging.info(f"Валидных: {len(valid)} из {len(data)}; причины: {dict(reasons)}")

    if not valid:
        stats["status"] = "нет данных"
        stats["error"] = "нет валидных записей"
        logging.warning("Нет валидных записей — загрузка в БД пропущена")
        send_email_report(f"[grader] Нет данных за {start} — {end}", _format_report(stats))
        return False

    ok = load_to_db(valid)
    if not ok:
        stats["status"] = "ошибка"
        stats["error"] = "не удалось загрузить данные в БД"
        logging.error("Скрипт завершён с ошибкой: не удалось загрузить данные в БД")
        send_email_report(f"[grader] Ошибка БД за {start} — {end}", _format_report(stats))
        return False

    stats["loaded"] = len(valid)
    logging.info(f"=== Скрипт завершён успешно: {len(valid)} записей загружено ===")
    send_email_report(f"[grader] Успех за {start} — {end}", _format_report(stats))
    return True


if __name__ == "__main__":
    setup_logging()

    parser = argparse.ArgumentParser(description="Загрузка статистики грейдера в PostgreSQL")
    parser.add_argument("--start", type=lambda v: parse_date_arg(v, end_of_day=False))
    parser.add_argument("--end", type=lambda v: parse_date_arg(v, end_of_day=True))
    args = parser.parse_args()

    if args.start and args.end:
        start, end = args.start, args.end
    elif args.start or args.end:
        parser.error("Укажите либо оба параметра --start и --end, либо ни одного")
    else:
        start, end = default_period()

    success = main(start, end)
    raise SystemExit(0 if success else 1)