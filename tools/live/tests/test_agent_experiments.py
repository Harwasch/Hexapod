from agent.vision import Local
from experiments.agent import e1, e2, e3


async def test_metric_experiments_offline():
    positions = await e1(Local())
    assert positions["found"] == positions["targets"] == 10
    assert positions["p50_p95_cm"][1] > 0
    moves = e2()
    assert moves["hits"] > moves["false_alarms"]
    assert moves["false_alarms"] == 0
    loop = await e3()
    assert loop["refine"]["count"] >= 10
    assert loop["refine"]["accepted"] > 0
    assert loop["bad_texture"]["rollback"] > 0
    assert loop["refine"]["regressions"] == loop["bad_texture"]["regressions"] == 0
