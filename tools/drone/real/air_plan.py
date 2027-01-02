"""Preregistered before comparing policies. Do not tune on REPORT."""

CHOOSE = ("1_desk", "1_rpy", "1_floor", "3_nostructure_notexture_far")
REPORT = ("1_desk2", "1_room", "1_xyz", "2_large_with_loop")

# label, minimum distinct eligible views, minimum angle between a pair (deg)
CANDIDATES = (
    ("two_5", 2, 5),
    ("two_15", 2, 15),
    ("three_15", 3, 15),
    ("three_30", 3, 30),
    ("four_45", 4, 45),
)
