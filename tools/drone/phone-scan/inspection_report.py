"""Score camera objections separately from blind stops and unrelated vetoes."""
import argparse
import collections
from pathlib import Path
from typing import NamedTuple


class Trial(NamedTuple):
    held: bool
    kind: str
    seed: int
    site: str
    frames: int
    usable: int
    alarms: int
    hits: int
    phone: bool
    height: float
    speed: float
    energy: float


def read(log):
    records = {}
    for line in log.read_text().splitlines():
        if not line.startswith("reviewAlarm "):
            continue
        _, split, kind, seed, site, _, _, n, good, veto, hit, phone, height, v, e = line.split()
        row = Trial(split == "true",kind,int(seed),site,int(n),int(good),int(veto),
                    int(hit),phone == "true",float(height),float(v),float(e))
        key = row[:3]
        if key in records or row.hits & ~row.alarms:
            raise ValueError(key)
        records[key] = row
    return list(records.values())


def interval(values):
    return (round(min(values),5),round(max(values),5)) if values else None


def summary(rows):
    empty = [r for r in rows if r.kind == "empty"]
    kinds = ["cord","lamp","edge","door","hand","glass","pole","branch"]
    if len(empty) != 216 or len(rows) != 856:
        raise ValueError("Incomplete audit")
    for site in ["homes","factory","ranch","all"]:
        sub = [r for r in empty if site == "all" or r.site == site]
        print("negative",site,len(sub),sum(r.usable for r in sub),sum(r.frames for r in sub),
              sum(4*r.usable >= 3*r.frames for r in sub))
    for mask in [1,2,4,3,5,6,7,8,15]:
        false = sum(bool(r.alarms & mask) for r in empty)
        print("mask",mask,"false",false,collections.Counter(r.site for r in empty if r.alarms & mask))
        for held in [False,True]:
            group = [r for r in rows if r.held == held and r.kind != "empty"]
            result = []
            for k in kinds:
                cases = [r for r in group if r.kind == k]
                if len(cases) != 40:
                    raise ValueError(k)
                result.append(sum(bool(r.hits & mask) for r in cases))
            print("held" if held else "original",*result,"total",sum(result),
                  "unrelated",sum(bool(r.alarms & mask) and not r.hits & mask for r in group))
            if mask in [7,15]:
                for tag,s in [("all",group),("silent",[r for r in group if not r.alarms & mask]),
                              ("missed by both",[r for r in group if not r.alarms & mask and not r.phone])]:
                    hits = [r for r in s if r.height > 0]
                    print(tag,len(hits),*(interval([r[i] for r in hits]) for i in (9,10,11)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("log",type=Path)
    summary(read(parser.parse_args().log))
