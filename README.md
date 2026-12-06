# Статистика грейдера → PostgreSQL

Скрипт забирает статистику попыток решения задач из API грейдера,
валидирует данные и загружает их в локальную PostgreSQL.

## Что делает скрипт

1. Настраивает логирование в `logs/YYYY-MM-DD.log` (хранит логи за последние 3 дня).
2. Запрашивает данные из API за указанный период (или за вчера — по умолчанию).
3. Парсит `passback_params` (python-литерал в одинарных кавычках) через `ast.literal_eval`.
4. Валидирует поля: `user_id`, `oauth_consumer_key`, `lis_result_sourcedid`,
   `lis_outcome_service_url`, `is_correct`, `attempt_type`, `created_at`.
   Невалидные записи отбрасываются со сводкой причин в логе.
5. Загружает валидные записи в таблицу `attempts` в PostgreSQL.

## Требования

- Python 3.13
- PostgreSQL (локально, порт 5432)
- Библиотеки: `requests`, `psycopg2-binary`

## Установка

```
pip install -r requirements.txt
```

Создайте базу данных:

```
CREATE DATABASE grader;
```

В `config.py` заполните `DB_CONFIG` (host, port, dbname, user, password).

## Запуск

За вчерашний день (UTC):

```
python main.py
```

За конкретный период (полный datetime):

```
python main.py --start "2023-05-31 00:00:00.000000" --end "2023-05-31 23:59:59.999999"
```

За конкретные даты (начало/конец дня подставятся автоматически):

```
python main.py --start 2023-05-31 --end 2023-05-31
```

## Структура проекта

```
python_project/
├── main.py          # основной скрипт
├── config.py        # конфигурация (API, БД, логи)
├── requirements.txt
├── README.md
├── .gitignore
└── logs/            # создаётся автоматически
```

## Схема таблицы `attempts`

| Поле | Тип | Описание |
|------|-----|----------|
| `id` | SERIAL PK | суррогатный ключ |
| `user_id` | TEXT NOT NULL | ID пользователя |
| `oauth_consumer_key` | TEXT | токен клиента (может быть пустым) |
| `lis_result_sourcedid` | TEXT NOT NULL | ссылка на блок задачи в ЛМС |
| `lis_outcome_service_url` | TEXT NOT NULL | URL для отправки оценки |
| `is_correct` | BOOLEAN | NULL для `run`, TRUE/FALSE для `submit` |
| `attempt_type` | TEXT NOT NULL | `run` или `submit` |
| `created_at` | TIMESTAMP NOT NULL | дата и время попытки (UTC) |

## Логирование

Логи пишутся в `logs/YYYY-MM-DD.log` и дублируются в консоль.
Формат: `YYYY-MM-DD HH:MM:SS,mmm LEVEL: сообщение`.
При запуске удаляются логи старше 3 дней.

## Известные ограничения

- Нет дедупликации: повторный запуск за тот же период добавит дубли.
  При необходимости очистите таблицу: `TRUNCATE attempts;`.
- API может отвечать медленно на широкие диапазоны (до минуты).
- `timeout` запроса — 120 секунд.

## Коды возврата

- `0` — успех (данные загружены).
- `1` — ошибка (API недоступен, нет валидных записей, ошибка БД, неверный период).
- `2` — ошибка аргументов командной строки (`argparse`).