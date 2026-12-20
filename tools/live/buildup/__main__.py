import argparse
import asyncio
from pathlib import Path

from buildup.worker import run

parser = argparse.ArgumentParser()
parser.add_argument("scene", help="API URL ending /scenes/<id>")
parser.add_argument("--ready", type=Path)
args = parser.parse_args()
asyncio.run(run(args.scene, args.ready))
