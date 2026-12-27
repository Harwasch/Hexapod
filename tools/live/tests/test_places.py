from sim.places import measure


def test_revisits_and_same_cell_lookalike():
    for same, accepted, cm, degrees, _ in measure():
        assert same == accepted
        if same:
            assert cm < 2 and degrees < 0.5
