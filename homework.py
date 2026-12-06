import logging
import logging.handlers
import os
import sys
import time
from http import HTTPStatus
from typing import List, Dict, Any

import requests
import telebot
from dotenv import load_dotenv

from exceptions import DataStructureError
import exceptions

load_dotenv()

PRACTICUM_TOKEN = os.getenv("PRACTICUM_TOKEN")
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

ENDPOINT = "https://practicum.yandex.ru/api/user_api/homework_statuses/"
RETRY_PERIOD = 600  # 10 минут
REQUEST_TIMEOUT = 10  # Время ожидания ответа от API в секундах

HEADERS = {"Authorization": f"OAuth {PRACTICUM_TOKEN}"}

HOMEWORK_VERDICTS = {
    "approved": "Работа проверена: ревьюеру всё понравилось. Ура!",
    "reviewing": "Работа взята на проверку ревьюером.",
    "rejected": "Работа проверена: у ревьюера есть замечания.",
}


def setup_logging():
    """Настраивает логирование в консоль и файл."""
    log_format = "%(asctime)s [%(levelname)s] %(message)s"
    handlers = [
        logging.StreamHandler(),
        logging.handlers.RotatingFileHandler(
            filename="program.log",
            mode="a",
            maxBytes=5_000_000,
            backupCount=5,
            encoding="utf-8",
        ),
    ]
    logging.basicConfig(
        level=logging.DEBUG,
        format=log_format,
        handlers=handlers,
    )


def check_tokens() -> bool:
    """Проверяет наличие всех необходимых переменных окружения."""
    required_vars = {
        "Practicum Token": PRACTICUM_TOKEN,
        "Telegram Bot Token": TELEGRAM_TOKEN,
        "Telegram Chat ID": TELEGRAM_CHAT_ID,
    }

    missing = [
        name
        for name, val in required_vars.items()
        if not val
    ]

    if missing:
        error_msg = (
            'Отсутствует обязательная переменная окружения: '
            f'{", ".join(missing)}'
        )
        logging.critical(error_msg)
        print(f"CRITICAL ERROR: {error_msg}", file=sys.stderr)
        return False

    logging.info("Все переменные окружения успешно загружены.")
    return True


def get_api_answer(timestamp: int) -> Dict[str, Any]:
    """Отправляет GET-запрос к API Практикума и возвращает JSON-ответ."""
    params = {"from_date": timestamp}

    try:
        response = requests.get(
            ENDPOINT,
            headers=HEADERS,
            params=params,
            timeout=REQUEST_TIMEOUT,
        )
    except requests.RequestException as e:
        raise exceptions.PracticumAPIError(
            "Не удалось соединиться с API",
            endpoint=ENDPOINT,
        ) from e

    if response.status_code != HTTPStatus.OK:
        raise exceptions.PracticumAPIError(
            "API недоступен",
            status_code=response.status_code,
            endpoint=ENDPOINT,
        )

    try:
        return response.json()
    except ValueError as e:
        raise exceptions.PracticumAPIError(
            "Неверный формат ответа от API",
            endpoint=ENDPOINT,
        ) from e


def check_response(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Проверяет ответ API и возвращает список работ."""
    if not isinstance(data, dict):
        raise TypeError("Ответ API не является словарем")

    if "homeworks" not in data:
        raise exceptions.DataStructureError(
            'В ответе API отсутствует ключ "homeworks"'
        )

    homeworks = data["homeworks"]
    if not isinstance(homeworks, list):
        raise TypeError('Под ключом "homeworks" должен быть список')

    if "current_date" not in data:
        raise exceptions.DataStructureError(
            'В ответе API отсутствует ключ "current_date"'
        )

    return homeworks


def parse_status(work: Dict[str, Any]) -> str:
    """Извлекает статус одной работы и возвращает сообщение для Telegram."""
    if not isinstance(work, dict):
        raise DataStructureError("Ожидался словарь одной работы")

    status = work.get("status")
    homework_name = work.get("homework_name")

    if status is None:
        raise exceptions.DataStructureError(
            "В данных работы отсутствует обязательный ключ 'status'"
        )

    if homework_name is None:
        raise exceptions.DataStructureError(
            "В данных работы отсутствует обязательный ключ 'homework_name'"
        )

    verdict = HOMEWORK_VERDICTS.get(status)
    if verdict is None:
        raise exceptions.UnknownStatusError(
            f"Статус '{status}' не задокументирован в API Практикума",
            received_status=status,
        )

    return f'Изменился статус проверки работы "{homework_name}". {verdict}'


def send_message(bot: telebot.TeleBot, message: str) -> None:
    """Отправляет сообщение в Telegram. Не выбрасывает исключения наружу."""
    try:
        bot.send_message(chat_id=TELEGRAM_CHAT_ID, text=message)
        logging.debug(
            f"Сообщение успешно отправлено в чат {TELEGRAM_CHAT_ID}: "
            f"{message[:100]}"
        )
    except Exception as e:
        logging.error(
            f"Не удалось отправить сообщение в Telegram: {e}",
            exc_info=True
        )


def process_homeworks(
        bot: telebot.TeleBot,
        homeworks: List[Dict[str, Any]]
) -> None:
    """Обрабатывает список работ: парсит статусы и отправляет сообщения."""
    if not homeworks:
        logging.debug("В ответе API нет новых статусов или список работ пуст.")
        return

    for work in homeworks:
        message = parse_status(work)
        send_message(bot, message)


def update_timestamp(api_data: Dict[str, Any], last_timestamp: int) -> int:
    """Обновляет last_timestamp на основе current_date из ответа API."""
    new_time = api_data.get("current_date")

    if isinstance(new_time, int) and new_time > last_timestamp:
        logging.debug(f"Обновлён timestamp: {new_time}")
        return new_time

    if new_time is None:
        logging.warning("current_date не найден, оставляем старое время.")
    elif not isinstance(new_time, int):
        logging.warning(
            f"current_date имеет неожиданный тип: {type(new_time)}, "
            "оставляем старое время."
        )
    return last_timestamp


def main():
    """Точка входа программы."""
    setup_logging()

    if not check_tokens():
        logging.critical("Критическая ошибка конфигурации. Остановка работы.")
        return

    bot = telebot.TeleBot(token=TELEGRAM_TOKEN)
    logging.info("Бот запущен. Начинаем периодическую проверку статусов.")

    last_timestamp = int(time.time())

    while True:
        try:
            api_data = get_api_answer(last_timestamp)
            homeworks = check_response(api_data)
            process_homeworks(bot, homeworks)
            last_timestamp = update_timestamp(api_data, last_timestamp)

        except exceptions.PracticumAPIError as e:
            logging.error("Ошибка API Практикума: %s", e)
            msg = (
                f"Ошибка API Практикума: {e}. "
                "Повторная попытка через 10 мин."
            )
            send_message(bot, msg)

        except exceptions.DataStructureError as e:
            logging.critical("Критическая ошибка структуры данных: %s", e)
            msg = f"Критическая ошибка структуры данных: {e}"
            send_message(bot, msg)

        except Exception as e:
            logging.exception("Сбой в работе программы: %s", e)
            msg = f"Сбой в работе программы: {e}"
            send_message(bot, msg)

        finally:
            # ✅ Этот блок выполнится всегда: и при успехе, и при любой ошибке
            time.sleep(RETRY_PERIOD)


if __name__ == "__main__":
    main()
