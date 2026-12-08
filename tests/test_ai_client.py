"""Tests for the AI client: OpenAI-compatible providers and role selection."""
import pytest
from unittest.mock import MagicMock, patch

from config import Config
import ai_client as ai_client_module
from ai_client import AIClient, get_ai_client, get_ai_client_for_role


@pytest.fixture(autouse=True)
def clear_client_cache():
    """Isolate the global client cache between tests."""
    ai_client_module._clients.clear()
    yield
    ai_client_module._clients.clear()


@pytest.fixture
def configured_providers(monkeypatch):
    """OpenRouter and OpenAI configured; Gemini and Ollama absent."""
    monkeypatch.setattr(Config, "OPENROUTER_API_KEY", "sk-or-test", raising=False)
    monkeypatch.setattr(Config, "OPENROUTER_MODEL", "or/default-model", raising=False)
    monkeypatch.setattr(Config, "OPENROUTER_TIMEOUT", 60, raising=False)
    monkeypatch.setattr(Config, "OPENAI_API_KEY", "sk-openai-test", raising=False)
    monkeypatch.setattr(Config, "OPENAI_BASE_URL", "http://localhost:9000/v1", raising=False)
    monkeypatch.setattr(Config, "OPENAI_MODEL", "gpt-test-default", raising=False)
    monkeypatch.setattr(Config, "OPENAI_TIMEOUT", 45, raising=False)
    monkeypatch.setattr(Config, "GOOGLE_API_KEY", "", raising=False)
    monkeypatch.setattr(Config, "OLLAMA_BASE_URL", "", raising=False)
    monkeypatch.setattr(Config, "OLLAMA_MODEL", "", raising=False)


def _chat_response(content="ok"):
    """Build a mocked successful /chat/completions response."""
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = {"choices": [{"message": {"content": content}}]}
    resp.raise_for_status.return_value = None
    return resp


class TestProviderSelection:
    def test_openai_provider_init(self, configured_providers):
        client = AIClient(provider="openai")
        assert client.use_openai is True
        assert client.base_url == "http://localhost:9000/v1"
        assert client.model == "gpt-test-default"
        assert client.default_timeout == 45

    def test_model_override(self, configured_providers):
        client = AIClient(provider="openai", model="llama-4-scout")
        assert client.model == "llama-4-scout"

    def test_auto_select_priority(self, configured_providers):
        # openrouter takes precedence over openai
        client = AIClient()
        assert client.use_openrouter is True
        assert client.use_openai is False

    def test_unconfigured_provider_falls_back(self, configured_providers):
        # ollama not configured -> fallback to auto-selection
        client = AIClient(provider="ollama")
        assert client.use_ollama is False
        assert client.use_openrouter is True

    def test_no_provider_raises(self, monkeypatch):
        monkeypatch.setattr(Config, "OPENROUTER_API_KEY", "", raising=False)
        monkeypatch.setattr(Config, "OPENAI_API_KEY", "", raising=False)
        monkeypatch.setattr(Config, "GOOGLE_API_KEY", "", raising=False)
        monkeypatch.setattr(Config, "OLLAMA_BASE_URL", "", raising=False)
        with pytest.raises(ValueError):
            AIClient()


class TestOpenAICompatibleGeneration:
    def test_openai_posts_chat_completions(self, configured_providers):
        client = AIClient(provider="openai")
        with patch.object(ai_client_module.requests, "post") as mock_post:
            mock_post.return_value = _chat_response("Hello world")
            result = client.generate_content("Question?", system_instruction="Be nice.")
        assert result == "Hello world"
        url = mock_post.call_args[0][0]
        assert url == "http://localhost:9000/v1/chat/completions"
        payload = mock_post.call_args[1]["json"]
        assert payload["model"] == "gpt-test-default"
        assert payload["messages"][0]["role"] == "system"
        # No explicit timeout -> provider-specific default_timeout
        assert mock_post.call_args[1]["timeout"] == 45

    def test_openrouter_and_openai_share_format(self, configured_providers):
        with patch.object(ai_client_module.requests, "post") as mock_post:
            mock_post.return_value = _chat_response("x")
            AIClient(provider="openrouter").generate_content("q")
            or_url = mock_post.call_args[0][0]
            AIClient(provider="openai").generate_content("q")
            oai_url = mock_post.call_args[0][0]
        assert or_url == "https://openrouter.ai/api/v1/chat/completions"
        assert oai_url == "http://localhost:9000/v1/chat/completions"

    def test_rate_limit_retry_429(self, configured_providers):
        client = AIClient(provider="openai")
        rate_limited = MagicMock()
        rate_limited.status_code = 429
        rate_limited.headers = {"Retry-After": "1"}
        rate_limited.json.return_value = {"error": {"message": "slow down"}}
        with patch.object(
            ai_client_module.requests, "post",
            side_effect=[rate_limited, _chat_response("after retry")]
        ), patch.object(ai_client_module.time, "sleep") as mock_sleep:
            result = client.generate_content("q")
        assert result == "after retry"
        mock_sleep.assert_called_once_with(1)


class TestRoleSelection:
    def test_role_basic_and_analysis(self, configured_providers, monkeypatch):
        monkeypatch.setattr(Config, "AI_PROVIDER_BASIC", "openai", raising=False)
        monkeypatch.setattr(Config, "AI_MODEL_BASIC", "tiny-llm", raising=False)
        monkeypatch.setattr(Config, "AI_PROVIDER_ANALYSIS", "openrouter", raising=False)
        monkeypatch.setattr(Config, "AI_MODEL_ANALYSIS", "", raising=False)

        basic = get_ai_client_for_role("basic")
        assert basic.use_openai is True
        assert basic.model == "tiny-llm"

        analysis = get_ai_client_for_role("analysis")
        assert analysis.use_openrouter is True
        # Empty AI_MODEL_ANALYSIS -> provider default model
        assert analysis.model == "or/default-model"

    def test_unknown_role_raises(self):
        with pytest.raises(ValueError):
            get_ai_client_for_role("nope")

    def test_client_cache_per_provider_model_pair(self, configured_providers):
        c1 = get_ai_client(provider="openai", model="m1")
        c2 = get_ai_client(provider="openai", model="m2")
        c3 = get_ai_client(provider="openai", model="m1")
        assert c1 is c3
        assert c1 is not c2
