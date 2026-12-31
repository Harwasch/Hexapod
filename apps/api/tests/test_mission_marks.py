import json
import sys
from pathlib import Path

from evals.drone_mission import run_marks as marks


def test_scripted_adapter(tmp_path: Path) -> None:
    written = marks.cases("written")
    assert len(written) == 60 and sum(row[1] in ("clarify", "draw") for row in written) == 20
    moments = marks.cases("moments")
    assert len(moments) == 40
    script = tmp_path / "fake.py"
    # Deliver replies in order without ever handing the targets to the real adapter.
    replies = []
    for row in written:
        replies.append(
            {
                "action": row[1],
                "ids": row[2].split() if len(row) > 2 else [],
                "direction": row[3] if len(row) > 3 else None,
                "exclude": row[4].split() if len(row) > 4 else [],
                "detail": row[5] if len(row) > 5 else "standard",
                "lower": row[6] if len(row) > 6 else None,
            }
        )
    replies.extend(
        {"action": "ask", "ids": ["b"]} if row[7] else {"action": "nothing", "ids": []}
        for row in moments
    )
    script.write_text("""import json,sys
from pathlib import Path
data=json.load(sys.stdin)
assert set(data)=={"system","content","schema","images"}
assert data["images"][0].startswith("/9j/")
assert "expected" not in data["content"]
queue=Path(__file__).with_suffix(".json")
replies=json.loads(queue.read_text())
print(json.dumps(replies.pop(0)))
queue.write_text(json.dumps(replies))
""")
    script.with_suffix(".json").write_text(json.dumps(replies))
    result = marks.run(f"{sys.executable} {script}", "scripted")
    assert result["passed"] and result["failures"] == [], result
    unclear = written[40]
    assert marks.score(unclear, marks.request(unclear, True), replies[0]) == (False, True)
    assert not marks.score(written[2], marks.request(written[2], True), replies[3])[0]
    assert not marks.score(moments[7], marks.request(moments[7], False), replies[60])[0]
