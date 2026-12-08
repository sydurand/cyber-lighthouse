"""Abstraction layer for AI providers.

Supported providers:
  - 'openrouter': OpenRouter API (OpenAI-compatible)
  - 'openai': any OpenAI-compatible Chat Completions API (OpenAI, Mistral,
    Groq, vLLM, LM Studio, LiteLLM...) — point OPENAI_BASE_URL at the endpoint
  - 'gemini': Google Gemini SDK (legacy)
  - 'ollama': local/self-hosted Ollama

Each AI *role* ('basic' / 'analysis') can use its own provider and model,
configured through AI_PROVIDER_BASIC / AI_MODEL_BASIC and
AI_PROVIDER_ANALYSIS / AI_MODEL_ANALYSIS in .env.
"""
import requests
import time
import threading
from logging_config import logger
from config import Config
from optimization import increment_active_llm_requests, decrement_active_llm_requests

# OpenRouter exposes the OpenAI Chat Completions schema
OPENROUTER_BASE_URL = "https://openrouter.ai/api/v1"

# Auto-selection priority when no provider is forced
PROVIDER_PRIORITY = ("openrouter", "openai", "gemini", "ollama")


class AIClient:
    """Unified client for AI providers."""

    def __init__(self, provider: str = None, model: str = None):
        """
        Initialize the appropriate AI provider.

        Args:
            provider: Force a specific provider ('ollama', 'openrouter',
                      'openai', 'gemini'). If None (or not configured),
                      auto-select based on available config.
            model: Optional model override for the selected provider.
                   If None, use the provider's configured default model.
        """
        self.provider_name = provider
        self.model_override = (model or "").strip() or None
        self.use_openrouter = False
        self.use_openai = False
        self.use_gemini = False
        self.use_ollama = False
        self.api_key = None
        self.base_url = None
        self.default_timeout = 60

        # Validate configuration
        available = {
            "openrouter": bool(Config.OPENROUTER_API_KEY),
            "openai": bool(Config.OPENAI_API_KEY),
            "gemini": bool(Config.GOOGLE_API_KEY),
            "ollama": bool(Config.OLLAMA_BASE_URL and Config.OLLAMA_MODEL),
        }

        if not any(available.values()):
            raise ValueError(
                "At least one AI provider must be configured: "
                "OPENROUTER_API_KEY, OPENAI_API_KEY, GOOGLE_API_KEY, "
                "or OLLAMA_BASE_URL+OLLAMA_MODEL"
            )

        if provider and available.get(provider):
            self._init_provider(provider)
        else:
            if provider:
                logger.warning(
                    f"Requested provider '{provider}' is not configured — "
                    f"falling back to auto-selection."
                )
            # Auto-select: first configured provider by priority
            for name in PROVIDER_PRIORITY:
                if available[name]:
                    self._init_provider(name)
                    break

    def _init_provider(self, name: str):
        """Dispatch to the right provider initializer."""
        {
            "openrouter": self._init_openrouter,
            "openai": self._init_openai,
            "gemini": self._init_gemini,
            "ollama": self._init_ollama,
        }[name]()

    def _init_openrouter(self):
        """Initialize OpenRouter provider (OpenAI-compatible endpoint)."""
        self.use_openrouter = True
        self.api_key = Config.OPENROUTER_API_KEY
        self.base_url = OPENROUTER_BASE_URL
        self.model = self.model_override or Config.OPENROUTER_MODEL
        self.provider = "OpenRouter"
        self.default_timeout = Config.OPENROUTER_TIMEOUT
        logger.info(f"Using OpenRouter with model: {self.model}")

    def _init_openai(self):
        """Initialize generic OpenAI-compatible provider."""
        self.use_openai = True
        self.api_key = Config.OPENAI_API_KEY
        self.base_url = (Config.OPENAI_BASE_URL or "https://api.openai.com/v1").rstrip("/")
        self.model = self.model_override or Config.OPENAI_MODEL
        self.provider = "OpenAI"
        self.default_timeout = Config.OPENAI_TIMEOUT
        logger.info(f"Using OpenAI-compatible API at {self.base_url} with model: {self.model}")

    def _init_gemini(self):
        """Initialize Gemini provider."""
        from google import genai
        self.use_gemini = True
        # Apply the configured timeout at the SDK level: generate_content() had
        # no timeout forwarding before, so callers' timeouts were silently ignored.
        try:
            from google.genai import types as genai_types
            http_options = genai_types.HttpOptions(timeout=Config.GEMINI_TIMEOUT * 1000)
            self.client = genai.Client(api_key=Config.GOOGLE_API_KEY, http_options=http_options)
        except (AttributeError, TypeError):
            # Older SDK without HttpOptions: fall back to default client
            self.client = genai.Client(api_key=Config.GOOGLE_API_KEY)
        self.api_key = Config.GOOGLE_API_KEY
        self.model = self.model_override or Config.GEMINI_MODEL
        self.provider = "Gemini"
        self.default_timeout = Config.GEMINI_TIMEOUT
        logger.info(f"Using Gemini with model: {self.model}")

    def _init_ollama(self):
        """Initialize Ollama provider."""
        self.use_ollama = True
        self.base_url = Config.OLLAMA_BASE_URL.rstrip("/")
        self.model = self.model_override or Config.OLLAMA_MODEL
        self.provider = "Ollama"
        self.default_timeout = Config.OLLAMA_TIMEOUT
        logger.info(f"Using Ollama with model: {self.model} at {self.base_url}")

    def generate_content(
        self,
        prompt: str,
        system_instruction: str = "",
        temperature: float = 0.2,
        timeout: int = None
    ) -> str:
        """
        Generate content using the configured AI provider.

        Args:
            prompt: The user prompt/content to analyze
            system_instruction: System instruction for the model
            temperature: Temperature for response generation (0.0-1.0)
            timeout: Request timeout in seconds (None -> provider default,
                     see self.default_timeout)

        Returns:
            Generated text response
        """
        if timeout is None:
            timeout = self.default_timeout
        try:
            increment_active_llm_requests()
            if self.use_openrouter or self.use_openai:
                return self._openai_compatible_generate(
                    prompt, system_instruction, temperature, timeout
                )
            elif self.use_gemini:
                return self._gemini_generate(
                    prompt, system_instruction, temperature
                )
            else:
                return self._ollama_generate(
                    prompt, system_instruction, temperature, timeout
                )
        finally:
            decrement_active_llm_requests()

    def _openai_compatible_generate(
        self,
        prompt: str,
        system_instruction: str,
        temperature: float,
        timeout: int = None
    ) -> str:
        """Generate content using any OpenAI-compatible /chat/completions API.

        Shared by OpenRouter and the generic OpenAI provider, with rate
        limit (429) handling and exponential backoff.
        """
        max_retries = 3
        retry_delay = 1
        request_timeout = timeout if timeout is not None else self.default_timeout
        endpoint = f"{self.base_url}/chat/completions"
        provider_label = self.provider

        for attempt in range(max_retries):
            try:
                headers = {
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                }

                messages = []
                if system_instruction:
                    messages.append({
                        "role": "system",
                        "content": system_instruction
                    })

                messages.append({
                    "role": "user",
                    "content": prompt
                })

                payload = {
                    "model": self.model,
                    "messages": messages,
                    "temperature": temperature,
                }

                logger.debug(f"{provider_label} request (attempt {attempt + 1}/{max_retries}): {self.model}")
                response = requests.post(
                    endpoint,
                    headers=headers,
                    json=payload,
                    timeout=request_timeout
                )

                # Check for rate limit (429)
                if response.status_code == 429:
                    # Extract retry-after if available
                    retry_after = response.headers.get("Retry-After")
                    if retry_after:
                        try:
                            wait_time = int(retry_after)
                        except ValueError:
                            wait_time = retry_delay * (2 ** attempt)
                    else:
                        wait_time = retry_delay * (2 ** attempt)

                    error_data = response.json()
                    error_msg = error_data.get("error", {}).get("message", "Rate limited")
                    logger.warning(
                        f"{provider_label} rate limited (429): {error_msg}. "
                        f"Retrying in {wait_time}s... (attempt {attempt + 1}/{max_retries})"
                    )

                    if attempt < max_retries - 1:
                        time.sleep(wait_time)
                        continue
                    else:
                        raise requests.exceptions.HTTPError(
                            f"Rate limited after {max_retries} attempts: {error_msg}"
                        )

                response.raise_for_status()
                result = response.json()

                if "choices" not in result or not result["choices"]:
                    raise ValueError(f"No content in {provider_label} response")

                return result["choices"][0]["message"]["content"]

            except requests.exceptions.RequestException as e:
                # raise_for_status() alone hides the provider's actual error
                # message (e.g. "model not found" on a 404) — log the body too
                body_snippet = ""
                failed_resp = getattr(e, "response", None)
                if failed_resp is not None:
                    body_snippet = f" | response body: {failed_resp.text[:300]}"
                logger.error(f"{provider_label} API error (attempt {attempt + 1}): {e}{body_snippet}")
                if attempt == max_retries - 1:
                    raise
                time.sleep(retry_delay * (2 ** attempt))
            except Exception as e:
                logger.error(f"Error generating content with {provider_label} (attempt {attempt + 1}): {e}")
                if attempt == max_retries - 1:
                    raise
                time.sleep(retry_delay * (2 ** attempt))

    def _gemini_generate(
        self,
        prompt: str,
        system_instruction: str,
        temperature: float
    ) -> str:
        """Generate content using Gemini API."""
        try:
            from google.genai import types

            logger.debug(f"Sending request to Gemini: {self.model}")
            response = self.client.models.generate_content(
                model=self.model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    system_instruction=system_instruction,
                    temperature=temperature,
                ),
            )

            return response.text or ""

        except Exception as e:
            logger.error(f"Error generating content with Gemini: {e}")
            raise

    def _ollama_generate(
        self,
        prompt: str,
        system_instruction: str,
        temperature: float,
        timeout: int = None
    ) -> str:
        """Generate content using Ollama API."""
        max_retries = 3
        retry_delay = 2
        # Use passed timeout if provided, otherwise fall back to provider default
        request_timeout = timeout if timeout is not None else self.default_timeout
        # (removed: max(..., Config.OLLAMA_TIMEOUT) used to override short caller
        # timeouts like 30s with the 120s config floor)

        for attempt in range(max_retries):
            try:
                messages = []
                if system_instruction:
                    messages.append({
                        "role": "system",
                        "content": system_instruction
                    })
                messages.append({
                    "role": "user",
                    "content": prompt
                })

                payload = {
                    "model": self.model,
                    "messages": messages,
                    "stream": False,
                    "options": {
                        "temperature": temperature,
                    }
                }


                response = requests.post(
                    f"{self.base_url}/api/chat",
                    json=payload,
                    timeout=request_timeout
                )

                response.raise_for_status()
                result = response.json()

                if "message" not in result or "content" not in result["message"]:
                    raise ValueError("No content in Ollama response")

                return result["message"]["content"]

            except requests.exceptions.ConnectionError as e:
                logger.error(f"Ollama connection failed (attempt {attempt + 1}): {e}")
                if attempt == max_retries - 1:
                    raise
                time.sleep(retry_delay)
            except requests.exceptions.RequestException as e:
                logger.error(f"Ollama API error (attempt {attempt + 1}): {e}")
                if attempt == max_retries - 1:
                    raise
                time.sleep(retry_delay)
            except Exception as e:
                logger.error(f"Error generating content with Ollama (attempt {attempt + 1}): {e}")
                if attempt == max_retries - 1:
                    raise


# Global client instances with thread safety
_clients = {}
_client_lock = threading.Lock()


def get_ai_client(provider: str = None, model: str = None) -> AIClient:
    """Get or create the global AI client instance (thread-safe).

    Args:
        provider: Optional provider name ('ollama', 'openrouter', 'openai', 'gemini').
        model: Optional model override for the chosen provider.
               Creates a separate cached instance per (provider, model) pair.
    """
    cache_key = f"{provider or 'default'}:{model or ''}"
    if cache_key not in _clients:
        with _client_lock:
            if cache_key not in _clients:
                _clients[cache_key] = AIClient(provider=provider, model=model)
    return _clients[cache_key]


def get_ai_client_for_role(role: str) -> AIClient:
    """Get the cached AI client configured for a use-case role.

    Args:
        role: 'basic' (relevance filtering, tags, clustering verification,
              rapid alerts) or 'analysis' (article analysis, daily synthesis).
              Provider and model come from Config (AI_PROVIDER_* / AI_MODEL_*).
    """
    provider, model = Config.get_ai_role_config(role)
    return get_ai_client(provider=provider or None, model=model or None)
