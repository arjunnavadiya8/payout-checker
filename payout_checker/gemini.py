"""The only file that talks to Google Gemini."""
from google import genai
from google.genai import types

from .ai import service_error
from .notes import Reply


class Gemini:
    def __init__(self, key: str, model: str, base_url: str | None = None,
                 timeout_seconds: float = 30, first_retry_seconds: float = 2):
        self.model = model
        self.client = genai.Client(api_key=key, http_options=types.HttpOptions(
            base_url=base_url, timeout=int(timeout_seconds * 1000),
            retry_options=types.HttpRetryOptions(attempts=4, initial_delay=first_retry_seconds, max_delay=30)))

    def __call__(self, instructions: str, prompt: str, schema: dict) -> Reply:
        try:
            result = self.client.interactions.create(
                model=self.model, input=prompt, system_instruction=instructions,
                store=False,    # ask Google not to keep the request for later retrieval
                response_format={"type": "text", "mime_type": "application/json", "schema": schema},
                generation_config={"max_output_tokens": 2048})
        except Exception as e:  # the SDK keeps this API's error classes in a private module
            raise service_error("Gemini", e) from e
        used = result.usage
        return Reply(result.output_text or "",
                     (used and used.total_input_tokens) or 0,
                     ((used and used.total_output_tokens) or 0) + ((used and used.total_thought_tokens) or 0))
