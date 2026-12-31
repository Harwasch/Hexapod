"""Trust the inline initializers shipped with this FastAPI build only."""

import base64
import hashlib
import re

from fastapi.openapi.docs import get_swagger_ui_html, get_swagger_ui_oauth2_redirect_html


def docs_policy() -> str:
    hashes = []
    for page in (
        get_swagger_ui_html(
            openapi_url="/api/v1/openapi.json",
            title="",
            oauth2_redirect_url="/docs/oauth2-redirect",
        ),
        get_swagger_ui_oauth2_redirect_html(),
    ):
        (script,) = re.findall(b"<script>(.*?)</script>", bytes(page.body), re.S)
        hashes.append("'sha256-" + base64.b64encode(hashlib.sha256(script).digest()).decode() + "'")
    return (
        "default-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'; "
        "connect-src 'self'; img-src 'self' data: https://fastapi.tiangolo.com; "
        "style-src 'unsafe-inline' https://cdn.jsdelivr.net; "
        "script-src https://cdn.jsdelivr.net/npm/swagger-ui-dist@5/ "
        + " ".join(hashes)
        + "; report-uri /api/v1/csp-report"
    )
