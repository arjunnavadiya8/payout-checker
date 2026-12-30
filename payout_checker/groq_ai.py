"""The only file that talks to Groq."""
import groq

from .ai import service_error
from .notes import Reply


class GroqAI:
    def __init__(self, key: str, model: str, base_url: str | None = None, timeout_seconds: float = 30, retries: int = 6):
        self.model = model
        # The SDK waits as long as Groq asks before each retry.
        self.client = groq.Groq(api_key=key, base_url=base_url, timeout=timeout_seconds, max_retries=retries)

    def __call__(self, instructions: str, prompt: str, schema: dict) -> Reply:
        strict = {**schema, "additionalProperties": False}      # required by Groq's strict mode
        try:
            result = self.client.chat.completions.create(
                model=self.model, max_completion_tokens=2048,
                messages=[{"role": "system", "content": instructions}, {"role": "user", "content": prompt}],
                response_format={"type": "json_schema", "json_schema": {"name": "verdict", "strict": True, "schema": strict}})
        except groq.APIError as e:
            if "json_validate_failed" in str(e):    # a badly formed answer, not a wrong setting
                return Reply("")
            raise service_error("Groq", e) from e
        used = result.usage
        return Reply(result.choices[0].message.content or "", used.prompt_tokens if used else 0,
                     used.completion_tokens if used else 0)
