"""Run in Blender with -- <output directory> <asset name>."""

import sys
from importlib import import_module
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from geometry import export

folder, name = sys.argv[sys.argv.index("--") + 1 :]
import_module(name).model()
export(folder, name)
