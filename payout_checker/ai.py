"""Choose an AI service, find its key, and work out what it cost."""
import importlib
import os
from pathlib import Path

from .notes import Ask, ServiceError, SetupError

# service: (module, class, default model, notes sent at the same time)
SERVICES = {
    "gemini": ("gemini", "Gemini", "gemini-3.5-flash-lite", 4),
    "groq": ("groq_ai", "GroqAI", "openai/gpt-oss-120b", 1),    # its request limits are low
}
# USD per million tokens, (input, output), paid tier, checked 30 December 2026.
PRICES = {"gemini-3.5-flash-lite": (0.30, 2.50), "openai/gpt-oss-120b": (0.33, 0.71)}


def read_env(env_file: Path) -> dict[str, str]:
    values = {}
    if env_file.exists():
        for line in env_file.read_text(encoding="utf-8-sig").splitlines():
            name, sep, value = line.partition("=")
            if sep and not name.lstrip().startswith("#"):
                values[name.strip()] = value.strip().strip("\"'")
    return values


def read_settings(service: str, env_file: Path) -> tuple[str, str]:
    """Return (key, model). Real environment variables win over the .env file."""
    values = read_env(env_file)
    get = lambda name: os.environ.get(name) or values.get(name, "")
    prefix = service.upper()
    key = get(f"{prefix}_API_KEY")
    if not key or key == "your-key-here":
        raise SetupError(f"No {service} key found. Copy .env.example to {env_file} and set {prefix}_API_KEY.")
    return key, get(f"{prefix}_MODEL") or SERVICES[service][2]


def connect(service: str, env_file: Path) -> tuple[Ask, str, int]:
    """Return (function that asks the AI, model, how many notes to send at once)."""
    key, model = read_settings(service, env_file)
    module, name, _, workers = SERVICES[service]
    return getattr(importlib.import_module(f".{module}", __package__), name)(key, model), model, workers


def cost_text(model: str, input_tokens: int, output_tokens: int) -> str:
    text = f"{input_tokens + output_tokens} tokens"
    if model in PRICES:
        price_in, price_out = PRICES[model]
        text += f", about ${(input_tokens * price_in + output_tokens * price_out) / 1_000_000:.4f} at paid prices"
    return text


def service_error(name: str, error: Exception) -> Exception:
    """Sort a failed call into 'fix your settings' or 'try again later'."""
    status = getattr(error, "status_code", None)
    if status == 429:
        return ServiceError(f"{name}'s rate limit was reached. Wait a while, then run again.")
    if status and 400 <= status < 500:
        return SetupError(f"{name} refused the request (error {status}). Check the key and model name.")
    return ServiceError(f"{name} could not be reached ({type(error).__name__}).")
