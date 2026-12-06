from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
LOG_DIR = BASE_DIR / "logs"
LOG_KEEP_DAYS = 3

API_URL = "https://api.itresume.ru/statistics/"
CLIENT = "Skillfactory"
CLIENT_KEY = "M2MGWS"

DB_CONFIG = {
    "host": "localhost",
    "port": 5432,
    "dbname": "grader",
    "user": "postgres",
    "password": "",
}

EMAIL_SENDER = ""
EMAIL_PASSWORD = ""
EMAIL_RECIPIENT = ""
SMTP_SERVER = "smtp.yandex.ru"
SMTP_PORT = 465

try:
    from config_local import (
        DB_PASSWORD,
        EMAIL_SENDER as _EMAIL_SENDER,
        EMAIL_PASSWORD as _EMAIL_PASSWORD,
        EMAIL_RECIPIENT as _EMAIL_RECIPIENT,
    )

    DB_CONFIG["password"] = DB_PASSWORD
    EMAIL_SENDER = _EMAIL_SENDER
    EMAIL_PASSWORD = _EMAIL_PASSWORD
    EMAIL_RECIPIENT = _EMAIL_RECIPIENT
except ImportError:
    pass