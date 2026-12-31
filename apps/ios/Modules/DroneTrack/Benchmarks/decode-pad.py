"""Prepare the delivered HEVC pictures in phone order, outside the repository."""
import hashlib
import json
import sys
from pathlib import Path

import av

source, output = map(Path, sys.argv[1:])
output.mkdir(exist_ok=True)
truth = {}
with (source / "truth.jsonl").open() as log:
    for line in log:
        row = json.loads(line)
        if "id" in row:
            truth[row["id"]] = row

decoder = av.CodecContext.create("hevc", "r")
decoder.thread_count = 1
manifest = []
with (output / "pad.y").open("wb") as pictures:
    for path in sorted(source.glob("[0-9]*.json")):
        sample = json.loads(path.read_text())
        row = truth[sample["id"]]
        packet = (source / f"{row['index']:05d}.hevc").read_bytes()
        if hashlib.sha256(packet).hexdigest() != sample["id"]:
            raise ValueError(path)
        (frame,) = decoder.decode(av.Packet(packet))
        if frame.is_corrupt or (frame.width, frame.height) != (480, 270):
            raise ValueError(path)
        pictures.write(frame.to_ndarray(format="gray").tobytes())
        manifest.append(dict(index=row["index"], time=sample["time"],
                             telemetry=sample["telemetry"], truth=row["body"]["position"]))
(output / "pad.json").write_text(json.dumps(manifest))
print(len(manifest), "received of", len(truth))
