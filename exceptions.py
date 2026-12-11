class PracticumAPIError(Exception):
    """Исключение для ошибок взаимодействия с API Практикума."""
    def __init__(self, message, endpoint=None, status_code=None):
        super().__init__(message)
        self.endpoint = endpoint
        self.status_code = status_code

    def __str__(self):
        base_msg = super().__str__()
        details = []
        if self.endpoint:
            details.append(f"эндпоинт: {self.endpoint}")
        if self.status_code:
            details.append(f"код ответа: {self.status_code}")
        if details:
            return f"{base_msg} ({', '.join(details)})"
        return base_msg


class DataStructureError(Exception):
    """Исключение для ошибок структуры данных, полученных от API."""
    pass


class UnknownStatusError(Exception):
    """Исключение для неизвестного статуса работы."""
    def __init__(self, message, received_status=None):
        super().__init__(message)
        self.received_status = received_status

    def __str__(self):
        base_msg = super().__str__()
        if self.received_status is not None:
            return f"{base_msg} (получен статус: {self.received_status})"
        return base_msg


class InvalidResponseTypeError(TypeError):
    """Исключение для неверного типа данных в ответе API."""
