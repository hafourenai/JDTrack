"""Keep query credentials out of application and HTTP client logs."""
import logging
import re


class RedactQuerySecrets(logging.Filter):
    _secret = re.compile(
        r"""([?&](?:key|api_key|apikey|token|access_token)=)[^&#\s"'<>]*""", re.IGNORECASE
    )

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        safe = self._secret.sub(r"\1[REDACTED]", message)
        if safe != message:
            record.msg, record.args = safe, ()
        return True


_redactor = RedactQuerySecrets()


def configure_http_logging() -> None:
    for name in ("httpx", "httpcore"):
        logger = logging.getLogger(name)
        logger.setLevel(logging.WARNING)
        logger.addFilter(_redactor)
    # Logger filters do not run on records propagated from child loggers.
    for logger in (logging.getLogger(), logging.getLogger("backend"), logging.getLogger("uvicorn")):
        for handler in logger.handlers:
            handler.addFilter(_redactor)
