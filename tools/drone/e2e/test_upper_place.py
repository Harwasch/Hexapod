import json

import batch
import ceilings
import pytest


def test_proofs_never_enter_the_normal_table(tmp_path):
    (tmp_path / "outcome.json").write_text(json.dumps(
        dict(ceiling=ceilings.label("map,pose"), upperLimit={"interval": 4})))
    with pytest.raises(ValueError, match="UPPER LIMIT"):
        ceilings.measure(tmp_path, "map,pose")


@pytest.mark.parametrize("arm,interval", [("map", 0), (None, 4), ("map,pose", 1)])
def test_proof_requires_ideal_position_and_allowed_interval(tmp_path, arm, interval):
    with pytest.raises(ValueError, match="UPPER LIMIT"):
        batch.fly(tmp_path, "homes:1", 30, ceiling=arm, proof=interval)
