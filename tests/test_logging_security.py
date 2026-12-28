import logging

import httpx

from backend.logging_security import configure_http_logging


def test_http_logging_suppresses_info_and_redacts_query_arguments(caplog):
    caplog.set_level(logging.INFO)
    configure_http_logging()
    url = "https://example.org/?key=secret1&api_key=secret2&APIKEY=secret3&token=secret4&access_token=secret5&unit=KMPH"
    with httpx.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200))) as client:
        client.get(url)
    logging.getLogger("httpcore.connection").info("HTTP request %s", url)
    assert not caplog.records
    logging.getLogger("httpx").warning("Failed %s", httpx.URL(url))
    logging.getLogger("other.worker").warning("Failed " + url)
    assert caplog.text.count("[REDACTED]") == 10
    assert "secret" not in caplog.text
    assert "unit=KMPH" in caplog.text
