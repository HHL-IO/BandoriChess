from urllib.parse import urlsplit, urlunsplit


GOOGLE_GENERATIVE_LANGUAGE_HOST = "generativelanguage.googleapis.com"
GOOGLE_OPENAI_BASE_PATH = "/v1beta/openai"
OPENAI_COMPAT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)


def openai_compat_headers(
    api_key: str = "",
    *,
    include_content_type: bool = True,
) -> dict[str, str]:
    headers = {"User-Agent": OPENAI_COMPAT_USER_AGENT}
    if include_content_type:
        headers["Content-Type"] = "application/json"
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def is_google_generative_language_url(api_url: str) -> bool:
    try:
        return urlsplit(api_url or "").netloc.lower() == GOOGLE_GENERATIVE_LANGUAGE_HOST
    except Exception:
        return False


def chat_completions_api_url(api_url: str) -> str:
    url = (api_url or "").rstrip("/")
    if not url:
        return url
    if is_google_generative_language_url(url):
        return _google_openai_chat_completions_url(url)
    if url.endswith("/chat/completions"):
        return url
    if url.endswith("/responses"):
        return url[: -len("/responses")] + "/chat/completions"
    parts = urlsplit(url)
    path = parts.path.rstrip("/")
    if path.endswith("/v1"):
        return urlunsplit((parts.scheme, parts.netloc, path + "/chat/completions", parts.query, parts.fragment))
    return url + "/chat/completions"


def responses_api_url(api_url: str) -> str:
    url = (api_url or "").rstrip("/")
    if not url:
        return url
    if is_google_generative_language_url(url):
        return chat_completions_api_url(url)
    if url.endswith("/responses"):
        return url
    if url.endswith("/chat/completions"):
        return url[: -len("/chat/completions")] + "/responses"
    parts = urlsplit(url)
    path = parts.path.rstrip("/")
    if path.endswith("/v1"):
        return urlunsplit((parts.scheme, parts.netloc, path + "/responses", parts.query, parts.fragment))
    return url + "/responses"


def sanitize_chat_body_for_url(body: dict, api_url: str) -> dict:
    """Return a sanitized copy; never mutate caller-owned request/history data."""
    result = dict(body)
    model_id = str(result.get("model", "") or "").lower()
    is_deepseek = "deepseek" in model_id
    if is_deepseek:
        # DeepSeek's OpenAI-compatible API uses ``thinking`` and
        # ``reasoning_effort``.  ``enable_thinking`` is a Qwen-style extension
        # and strict proxies reject the entire request when it is present.
        result.pop("enable_thinking", None)
    else:
        # reasoning_content is a DeepSeek message extension.  Keeping it in
        # stored history is useful, but unrelated providers may reject it.
        messages = result.get("messages")
        if isinstance(messages, list):
            result["messages"] = [
                {k: v for k, v in message.items() if k != "reasoning_content"}
                if isinstance(message, dict) else message
                for message in messages
            ]
    if not is_google_generative_language_url(api_url):
        return result
    result.pop("enable_thinking", None)
    result.pop("thinking", None)
    return result


def _google_openai_chat_completions_url(api_url: str) -> str:
    parts = urlsplit(api_url)
    path = parts.path.rstrip("/")
    if "/openai/chat/completions" in path:
        new_path = path
    elif "/openai" in path:
        new_path = path.split("/openai", 1)[0] + "/openai/chat/completions"
    else:
        new_path = GOOGLE_OPENAI_BASE_PATH + "/chat/completions"
    return urlunsplit((parts.scheme, parts.netloc, new_path, parts.query, parts.fragment))
