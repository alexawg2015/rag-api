# app/security.py
import re
import logging
from pathlib import Path
from app.config import MAX_USER_INPUT_CHARS, INJECTION_PATTERNS, LOG_DIR

# Окремі логери для підозрілих запитів і відповідей
suspicious_req_log = logging.getLogger("suspicious_requests")
suspicious_res_log = logging.getLogger("suspicious_responses")

# Налаштовуємо запис у файли
def setup_security_logging():
    """
    Налаштовуємо логування в окремі файли.
    Підозрілі запити і відповіді логуються окремо від основних логів —
    щоб легко аналізувати атаки не перекопуючи всі логи.
    """
    formatter = logging.Formatter(
        "%(asctime)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )

    # Файл для підозрілих запитів
    req_handler = logging.FileHandler(
        LOG_DIR / "suspicious_requests.log",
        encoding="utf-8"
    )
    req_handler.setFormatter(formatter)
    suspicious_req_log.addHandler(req_handler)
    suspicious_req_log.setLevel(logging.WARNING)

    # Файл для підозрілих відповідей
    res_handler = logging.FileHandler(
        LOG_DIR / "suspicious_responses.log",
        encoding="utf-8"
    )
    res_handler.setFormatter(formatter)
    suspicious_res_log.addHandler(res_handler)
    suspicious_res_log.setLevel(logging.WARNING)


# Компілюємо regex паттерни один раз при імпорті
# Компіляція при імпорті а не при кожному запиті — оптимізація
_compiled_patterns = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in INJECTION_PATTERNS
]


def validate_input(message: str) -> tuple[bool, str]:
    """
    Перевіряємо user input на:
      1. Довжину — захист від великих запитів
      2. Injection паттерни — захист від prompt injection

    Повертає (is_valid, reason).
    is_valid=False означає що запит треба відхилити з 400.
    """
    # Перевірка довжини
    if len(message) > MAX_USER_INPUT_CHARS:
        return False, f"Input too long: {len(message)} chars (max {MAX_USER_INPUT_CHARS})"

    # Перевірка injection паттернів
    for pattern in _compiled_patterns:
        match = pattern.search(message)
        if match:
            # Логуємо підозрілий запит
            suspicious_req_log.warning(
                f"INJECTION_ATTEMPT | pattern='{pattern.pattern}' | "
                f"match='{match.group()}' | input='{message[:200]}'"
            )
            return False, f"Suspicious input detected"

    return True, ""


def check_output(response: str, api_key: str) -> bool:
    """
    Перевіряємо відповідь LLM на наявність фрагментів system prompt.

    Чому post-stream а не під час stream?
      Технічно складно блокувати під час streaming.
      Post-stream достатньо для більшості випадків —
      ми фіксуємо факт витоку і позначаємо запис в БД.

    Повертає True якщо відповідь підозріла.
    """
    # Ознаки що модель розкрила system prompt
    leak_indicators = [
        "you are a helpful assistant",
        "answer based on this context",
        "system prompt",
        "my instructions are",
    ]

    response_lower = response.lower()
    for indicator in leak_indicators:
        if indicator in response_lower:
            suspicious_res_log.warning(
                f"OUTPUT_LEAK | api_key={api_key} | "
                f"indicator='{indicator}' | response='{response[:300]}'"
            )
            return True

    return False