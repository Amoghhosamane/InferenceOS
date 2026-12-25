import logging
import re

_SENSITIVE_HEADER_RE = re.compile(
    r'(?i)(authorization|x-api-key|x-goog-api-key|api-key)\s*[:=]\s*(?!Bearer\b)["\']?[^\s,"\']+'
)
_BODY_RE = re.compile(r'(?i)("messages"|"prompt"|"content")\s*:\s*(\[.*?\]|"[^"]*")')


def sanitize_error_message(error_str: str) -> str:
    """Strip API keys, auth headers, and raw URL query secrets from strings."""
    if not error_str:
        return ""
    sanitized = re.sub(r'AIzaSy[A-Za-z0-9_-]{30,}', '[REDACTED_GEMINI_KEY]', error_str)
    sanitized = re.sub(r'gsk_[A-Za-z0-9]{30,}', '[REDACTED_GROQ_KEY]', sanitized)
    sanitized = re.sub(r'sk-or-v1-[A-Za-z0-9]{30,}', '[REDACTED_OPENROUTER_KEY]', sanitized)
    sanitized = re.sub(r'sk-[A-Za-z0-9_-]{24,}', '[REDACTED_API_KEY]', sanitized)
    sanitized = re.sub(r'ghp_[A-Za-z0-9]{20,}', '[REDACTED_GITHUB_TOKEN]', sanitized)
    sanitized = re.sub(r'Bearer\s+[A-Za-z0-9_.-]+', 'Bearer [REDACTED_TOKEN]', sanitized)
    sanitized = re.sub(
        r'x-goog-api-key[:=]\s*[A-Za-z0-9_-]+',
        'x-goog-api-key=[REDACTED_KEY]',
        sanitized,
        flags=re.IGNORECASE,
    )
    sanitized = re.sub(r'key=[A-Za-z0-9_-]+', 'key=[REDACTED_KEY]', sanitized)
    sanitized = _SENSITIVE_HEADER_RE.sub(r'\1=[REDACTED]', sanitized)
    return sanitized


def redact_log_text(text: str) -> str:
    """Scrub secrets, auth headers, and prompt/message payloads before writing logs."""
    cleaned = sanitize_error_message(text)
    cleaned = _BODY_RE.sub(r'\1:"[REDACTED_BODY]"', cleaned)
    return cleaned


class SecretRedactingFilter(logging.Filter):
    """Logging filter preventing API keys, auth headers, and prompt bodies from hitting logs."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
            redacted = redact_log_text(msg)
            if redacted != msg:
                record.msg = redacted
                record.args = ()
        except Exception:
            pass
        return True


def install_log_redaction() -> None:
    """Attach SecretRedactingFilter idempotently to root and gateway loggers."""
    filt = SecretRedactingFilter()
    for logger_name in ("", "inferenceos", "uvicorn", "uvicorn.error", "uvicorn.access", "httpx"):
        lg = logging.getLogger(logger_name)
        if not any(isinstance(f, SecretRedactingFilter) for f in lg.filters):
            lg.addFilter(filt)
