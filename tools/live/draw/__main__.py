import argparse
import asyncio

from draw.worker import run

parser = argparse.ArgumentParser()
parser.add_argument("scene")
parser.add_argument("--simulate", action="store_true", help="Local simulated picture and no GPU")
args = parser.parse_args()
asyncio.run(run(args.scene, args.simulate))
