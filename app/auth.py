# app/auth.py
from fastapi import Header, HTTPException
from app.config import API_KEYS


def verify_key(x_api_key: str = Header()):
    """
    Перевіряємо API ключ.
    Повертаємо (key, tier) бо key потрібен для rate limiting.
    """
    if x_api_key not in API_KEYS:
        raise HTTPException(status_code=401, detail="Invalid API key")
    return x_api_key, API_KEYS[x_api_key]