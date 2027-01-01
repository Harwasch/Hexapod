"""Collect stereo inputs in a scratch build of the pinned Linux simulation."""
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path('tools/drone/e2e').resolve()))
import batch
import compare

def insert(path, anchor, code):
    s = path.read_text()
    assert s.count(anchor) == 1
    path.write_text(s.replace(anchor, anchor + code))

def instrument(root, ground):
    flags = wire(root, ground)
    loss = root/'Compare/Loss.swift'
    insert(loss, 'frame?.time = state.now + Double(link.received) / 1000', r"""
    if tick <= 2 {
      let boxes = site.world.boxes.map { [$0.low, $0.high] }
      try JSONEncoder().encode(boxes).write(to: URL(fileURLWithPath: directory + "/boxes.json"))
    }
    if let t = frame?.time {
      let q = exposure.camera
      let a = [t, q.position.x, q.position.y, q.position.z, q.rotation.x, q.rotation.y, q.rotation.z,
               q.rotation.w, reading.smearPixels, reading.skewPixels]
      FileHandle.standardError.write(Data("capture ".utf8) + (try JSONEncoder().encode(a)) + Data([10]))
    }""")
    stereo = root/'CTracking/Stereo.hpp'
    insert(stereo, '#include <deque>', '\n#include <cstdio>\n#include <cstdlib>\n#include <set>')
    insert(stereo, 'int phase = nextPhase;', '\n    const auto oldAttempts = attempts;')
    insert(stereo, 'reason = measured;', r"""
    static std::set<double> saved;
    auto file = fopen(getenv("WINDOWS"), "ab");
    auto put = [=](auto x) { fwrite(&x, sizeof(x), 1, file); };
    auto pixels = [=](const Image &im) {
      put(im.k);
      fwrite(im.pixels.data(), 1, im.pixels.size(), file);
    };
    auto view = [&](const Observation &o) {
      put(o.time); put(o.pose);
      if (saved.insert(o.time).second) pixels(o.image);
    };
    put(int(history.size())); put(phase); put(lastDepth); put(lastTracks);
    put(int(oldAttempts) - int(field)); put(width); put(height);
    put(spinSigma); put(speedNoise); put(yawNoise); put(int(field));
    view(now);
    for (const auto &o : history) view(o);
    if (raw) pixels(*raw);
    fclose(file);""")
    return flags

wire = compare.wire
compare.wire = instrument
out = Path(sys.argv[1]).resolve()
os.environ.update(DRONE_DEPTH_LOG='1')
batch.compile_pilot(out, dict(A='be0738b54',C='7b0cdd3d7',G=sys.argv[2],S='f302b3e0a'), None, 'own')
def flight(key):
    folder = out/key.replace(':','-')
    os.environ['WINDOWS'] = str(folder/'windows.bin')
    batch.fly(out, key, 60)
    assert (folder/'outcome.json').exists()

from multiprocessing import Pool
with Pool(3) as pool:
    pool.map(flight, sys.argv[3:])
