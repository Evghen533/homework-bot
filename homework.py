import os
import time
import logging
import logging.handlers
from typing import List, Dict, Any
from http import HTTPStatus

import requests
from dotenv import load_dotenv
import telebot
import exceptions

load_dotenv()

PRACTICUM_TOKEN = os.getenv("PRACTICUM_TOKEN")
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

ENDPOINT = "https://practicum.yandex.ru/api/user_api/homework_statuses/"
RETRY_PERIOD = 600  # 10 минут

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
        if not val or (isinstance(val, str) and not val.strip())
    ]

    if missing:
        error_msg = (
            f'Отсутствует обязательная переменная окружения: '
            f'{", ".join(missing)}'
        )
        logging.critical(error_msg)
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
            timeout=10,
        )
    except requests.RequestException as e:
        logging.error(f"Сбой при запросе к эндпоинту {ENDPOINT}: {e}")
        raise exceptions.PracticumAPIError(
            "Не удалось соединиться с API",
            endpoint=ENDPOINT,
        ) from e

    if response.status_code != HTTPStatus.OK:
        logging.error(
            f"Сбой в работе программы: Эндпоинт {ENDPOINT} недоступен. "
            f"Код ответа API: {response.status_code}"
        )
        raise exceptions.PracticumAPIError(
            "API недоступен",
            status_code=response.status_code,
            endpoint=ENDPOINT,
        )

    try:
        return response.json()
    except ValueError as e:
        logging.error(f"Ошибка парсинга JSON ответа от {ENDPOINT}: {e}")
        raise exceptions.PracticumAPIError(
            "Неверный формат ответа от API",
            endpoint=ENDPOINT,
        ) from e


def check_response(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Проверяет ответ API и возвращает список работ."""
    if not isinstance(data, dict):
        logging.error("Ответ API не является словарем.")
        raise TypeError("Ответ API не является словарем")

    if "homeworks" not in data:
        logging.error('В ответе API отсутствует ожидаемый ключ "homeworks".')
        raise TypeError('В ответе API отсутствует ключ "homeworks"')

    homeworks = data["homeworks"]
    if not isinstance(homeworks, list):
        logging.error('Под ключом "homeworks" должен быть список.')
        raise TypeError('Под ключом "homeworks" должен быть список')

    if "current_date" not in data:
        logging.error(
            'В ответе API отсутствует ожидаемый ключ "current_date".'
        )
        raise TypeError('В ответе API отсутствует ключ "current_date"')

    return homeworks


def parse_status(work: dict) -> str:
    """Извлекает статус одной работы и возвращает сообщение для Telegram."""
    if not isinstance(work, dict):
        raise TypeError("Ожидался словарь одной работы")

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
    """Отправляет сообщение в Telegram через pyTelegramBotAPI."""
    try:
        bot.send_message(chat_id=TELEGRAM_CHAT_ID, text=message)
        logging.debug(f"Сообщение успешно отправлено в чат {TELEGRAM_CHAT_ID}: {message[:100]}")
    except Exception as e:
        # Пробрасываем ошибку выше — её обработает main и залогирует как ERROR
        logging.error(f"Не удалось отправить сообщение в Telegram: {e}", exc_info=True)
        raise


def process_homeworks(bot: telebot.TeleBot, homeworks: List[Dict[str, Any]]) -> None:
    """Обрабатывает список работ: парсит статусы и отправляет сообщения."""
    if not homeworks:
        # Debug-логирование пустого списка допустимо: это не ошибка, а нормальный сценарий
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

    # Убрали комментарий: «Инициализация бота, которую ждут тесты»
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
            msg = f"Ошибка API Практикума: {e}. Повторная попытка через 10 мин."
            logging.error(msg)
            send_message(bot, msg)

        except exceptions.DataStructureError as e:
            msg = f"Критическая ошибка структуры данных: {e}"
            logging.critical(msg)
            send_message(bot, msg)

        except Exception as e:
            # Сюда попадают ошибки отправки в Telegram и прочие непредвиденные сбои
            msg = f"Сбой в работе программы: {e}"
            logging.error(msg, exc_info=True)
            try:
                send_message(bot, msg)
            except Exception as send_err:
                logging.critical(
                    f"Не удалось отправить сообщение об ошибке: {send_err}",
                    exc_info=True,
                )
            # Бот не останавливается — цикл продолжается

        time.sleep(RETRY_PERIOD)


if __name__ == "__main__":
    main()
