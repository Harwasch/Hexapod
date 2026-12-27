import argparse
import asyncio
from pathlib import Path

from buildup.worker import run

parser = argparse.ArgumentParser()
parser.add_argument("scene", help="API URL ending /scenes/<id>")
parser.add_argument("--ready", type=Path)
parser.add_argument("--gpu", action="store_true", help="Opt in to Modal L4 refinement")
args = parser.parse_args()
if args.gpu:
    from buildup.refine import gpu

    asyncio.run(gpu(args.scene, args.ready))
else:
    asyncio.run(run(args.scene, args.ready))
