# app/pricing.py
# Ціни в USD за 1 мільйон токенів
# Джерело: openrouter.ai/models
# Формат: {model: {input: ціна, output: ціна}}

PRICES: dict[str, dict[str, float]] = {
    # Безкоштовні моделі
    "google/gemma-4-31b-it:free":               {"input": 0.0,   "output": 0.0},
    "nvidia/nemotron-3-super-120b-a12b:free":   {"input": 0.0,   "output": 0.0},
    "deepseek/deepseek-v4-flash:free":          {"input": 0.0,   "output": 0.0},
    "openai/gpt-oss-120b:free":                 {"input": 0.0,   "output": 0.0},

    # Платні моделі
    "google/gemini-2.5-flash-lite":             {"input": 0.10,  "output": 0.40},
    "deepseek/deepseek-v4-flash":               {"input": 0.112, "output": 0.224},
    "openai/gpt-4o-mini":                       {"input": 0.15,  "output": 0.60},
    "anthropic/claude-3-haiku":                 {"input": 0.25,  "output": 1.25},
    "mistralai/mistral-7b-instruct":            {"input": 0.055, "output": 0.055},
}


def calculate_cost(model: str, input_tokens: int, output_tokens: int) -> float:
    """
    Рахуємо вартість запиту в USD.

    Формула: (input_tokens / 1_000_000) * input_price
           + (output_tokens / 1_000_000) * output_price

    Якщо модель невідома — повертаємо 0.0 і логуємо попередження.
    """
    if model not in PRICES:
        print(f"[Pricing] ⚠️  Невідома модель: {model}, cost=0.0")
        return 0.0

    prices = PRICES[model]
    cost = (input_tokens / 1_000_000) * prices["input"] \
         + (output_tokens / 1_000_000) * prices["output"]
    return round(cost, 8)  # 8 знаків після коми для малих сум