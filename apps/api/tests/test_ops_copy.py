from io import BytesIO
from typing import Any
from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError

from app.scripts import archive
from tests.test_db_backup import BUCKET, keys
from tests.test_db_backup import s3 as s3
from tests.test_ops_archive import SOURCE


@pytest.mark.parametrize("change", ["vanish", "replace", "empty", "denied", "churn"])
def test_changes(s3: Any, change: str) -> None:
    s3.create_bucket(Bucket=SOURCE)
    key = "captures/a/source/one"
    s3.put_object(Bucket=SOURCE, Key=key, Body=b"" if change == "empty" else b"original")
    s3.put_object(Bucket=SOURCE, Key="captures/b/source/two", Body=b"second")
    reader = Mock(wraps=s3)
    writer = Mock(wraps=s3)

    def get(**params: Any) -> Any:
        if params["Key"] == key:
            if change == "vanish":
                s3.delete_object(Bucket=SOURCE, Key=key)
            if change == "replace":
                s3.put_object(Bucket=SOURCE, Key=key, Body=b"new")
            if change in ("churn", "denied"):
                code = "AccessDenied" if change == "denied" else "PreconditionFailed"
                raise ClientError({"Error": {"Code": code}}, "GetObject")
        return s3.get_object(**params)

    reader.get_object.side_effect = get

    def copy() -> int:
        return archive.recordings(reader, SOURCE, writer, BUCKET, "archive/a/")

    if change in ("denied", "churn"):
        with pytest.raises(ClientError):
            copy()
        assert reader.get_object.call_count == (1 if change == "denied" else 3)
        return
    assert copy() == (1 if change == "vanish" else 2)
    assert all(call.kwargs["IfNoneMatch"] == "*" for call in writer.put_object.call_args_list)
    assert sum(k.endswith(".vanished") for k in keys(s3)) == int(change == "vanish")
    data = {}
    for k in keys(s3):
        if k.endswith(".json"):
            output = BytesIO()
            source = archive.download(s3, BUCKET, k, output)
            data[source] = output.getvalue()
    assert data["captures/b/source/two"] == b"second"
    if change != "vanish":
        assert data[key] == (b"" if change == "empty" else b"new")
