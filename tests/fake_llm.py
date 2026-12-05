"""A stand-in for anthropic.AsyncAnthropic: records each call and returns a fixed reply."""

from types import SimpleNamespace


class FakeLLM:
    def __init__(self, reply: str = "", error: Exception | None = None):
        self.reply = reply
        self.error = error
        self.calls: list[dict] = []
        self.messages = self  # so the code can call fake.messages.create(...)

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return SimpleNamespace(content=[SimpleNamespace(text=self.reply)])

    @property
    def last_prompt(self) -> str:
        return self.calls[-1]["messages"][0]["content"]
