from app.providers.local_qwen_provider import LocalQwenProvider


class FakeResponse:
    def raise_for_status(self):
        return None

    def json(self):
        return {"message": {"content": "Yes, I can help."}}


class FakeClient:
    def __init__(self, timeout):
        self.timeout = timeout

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def post(self, url, json):
        self.url = url
        self.payload = json
        return FakeResponse()


def test_qwen3_chat_disables_reasoning_and_bounds_output(monkeypatch):
    provider = LocalQwenProvider("http://127.0.0.1:11434/v1")
    captured = {}

    class CapturingClient(FakeClient):
        def post(self, url, json):
            captured["url"] = url
            captured["payload"] = json
            return super().post(url, json)

    monkeypatch.setattr(provider, "get_selected_model", lambda: "qwen3:4b")
    monkeypatch.setattr("app.providers.local_qwen_provider.httpx.Client", CapturingClient)

    answer = provider.generate("Do you know Kannada?")

    assert answer == "Yes, I can help."
    assert captured["url"].endswith("/api/chat")
    assert captured["payload"]["think"] is False
    assert captured["payload"]["options"]["num_predict"] == 512
    assert captured["payload"]["options"]["num_ctx"] == 4096
