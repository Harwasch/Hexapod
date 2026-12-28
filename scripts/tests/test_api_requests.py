import importlib.util
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "api_requests", Path(__file__).parents[1] / "api_requests.py"
)
assert SPEC and SPEC.loader
requests = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(requests)

ID = "00000000-0000-4000-8000-000000000001"


def test_only_time_method_route_and_status_are_printed():
    lines = [
        f'2026-12-27T16:29:22Z app[1] sjc [info]INFO: 10.0.0.9:1 - "POST /api/v1/captures/{ID}'
        '/bundle-upload?key=hidden HTTP/1.1" 201 Created',
        '2026-12-27T16:29:23Z {"message": "10.0.0.9:1 - \\"GET /api/v1/me HTTP/1.1\\" 401"}',
        '2026-12-27T16:29:23Z "GET /api/v1/sites/my-home-office HTTP/1.1" 200',
        "2026-12-27T16:29:24Z Traceback: secret https://r2/?X-Amz-Signature=hidden",
    ]
    assert list(requests.summary(lines)) == [
        "2026-12-27T16:29:22 POST /api/v1/captures/*/bundle-upload 201",
        "2026-12-27T16:29:23 GET /api/v1/me 401",
        "2026-12-27T16:29:23 GET /api/v1/sites/* 200",
    ]
