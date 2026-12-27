import importlib.util
from pathlib import Path

SPEC = importlib.util.spec_from_file_location(
    "unfinished_uploads", Path(__file__).parents[1] / "unfinished_uploads.py"
)
assert SPEC and SPEC.loader
uploads = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(uploads)


def test_only_counts_bytes_and_times_are_printed(monkeypatch, capsys):
    def s3api(command, *args):
        assert command in ("list-multipart-uploads", "list-parts")
        if command == "list-parts":
            return {"Parts": [{"LastModified": "T2", "Size": 5}, {"LastModified": "T1", "Size": 7}]}
        return {"Uploads": [{"Initiated": "T0", "Key": "captures/hidden", "UploadId": "-hidden"}]}

    monkeypatch.setattr(uploads, "s3api", s3api)
    uploads.main("hidden-bucket")
    out = capsys.readouterr().out
    assert "started T0: 2 parts, 12 bytes, parts from T1 to T2" in out
    assert "hidden" not in out
