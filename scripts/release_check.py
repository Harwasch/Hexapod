"""Check that a release kept every existing place open, and shut to strangers.

Dispatch-only (.github/workflows/phone-smoke.yml, check = before or access); stdlib only.
before, access and models only read: no scan, upload, job or report is created. The log is public, so it prints
counts and statuses, never a name, id, URL or response body.

before   counts what the operator key can open, to compare with after the release.
access   the same, plus: signed-out and made-up keys are refused (docs/SCAN_LOCKDOWN.md),
         one upload or site by its exact id included, and the phone key still works.
web      every public page of the website answers with its own scripts, the live bundle is
         served, and the public report form's list is shut. The earlier globe app answers at
         its own address, old links to it still arrive, and no page of the website names it.
sim      opens each place's robot physics as the Simulator does, which queues the conversion
         of a place that has none, and says how each came out.
models   downloads every finished model shown, whole, as the 3D view does, and prints one
         checksum of them all: the same before and after their files move is no change.
"""

import argparse
import hashlib
import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import uuid
from collections import Counter

PLACE_READS = ("", "/snapshot", "/lod", "/sensors", "/activity", "/versions")
WEB = "https://twin-web-f57.pages.dev"
PAGES = (
    "/",
    "/scene",
    "/scan",
    "/camera",
    "/report",
    "/privacy",
    "/terms",
    "/signed-in",
    "/globe-embed",
)
# The earlier globe app's own address and pages (apps/web/src/sites.ts).
GLOBE = "https://globe.twin-web-f57.pages.dev"
MOVED = ("/view", "/upload", "/admin", "/worlds", "/landing", "/finder")
GLOBE_LINK = re.compile(r"\b(?:view|upload|admin|worlds|landing|finder)\.html\b|globe\.twin-web")
SIM_WAIT_S, SIM_POLL_S = 420, 15
SHUT = ("/captures", "/sites", "/jobs", "/scenes")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A file read answers with a redirect to storage: that is a yes, and following it
    would send the key there."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def problem(error):
    """The JSON a refusal carries, if any: its `code` says why."""
    try:
        return json.load(error)
    except ValueError:
        return None


class Release:
    def __init__(self, origin, operator, phone):
        self.base = origin.rstrip("/") + "/api/v1"
        self.keys = {
            "operator": operator,
            "phone": phone,
            "none": "",
            "made-up": "junk",
        }
        self.failed = False
        self.opener = urllib.request.build_opener(NoRedirect())

    def get(self, path, who, *, body=None, headers=None):
        """(status, parsed JSON or None). Reads at most the first bytes of a file."""
        request = urllib.request.Request(self.base + path, headers=headers or {})
        if self.keys[who]:
            request.add_header("Authorization", "Bearer " + self.keys[who])
        if body is not None:
            request.data = json.dumps(body).encode()
            request.add_header("Content-Type", "application/json")
        for attempt in range(3):
            try:
                with self.opener.open(request, timeout=60) as response:
                    kind = response.headers.get("Content-Type", "")
                    if "json" in kind:
                        return response.status, json.load(response)
                    response.read(1024)
                    return response.status, None
            except urllib.error.HTTPError as error:
                if error.code not in (502, 503, 504) or attempt == 2:
                    return error.code, problem(error)
            except (urllib.error.URLError, TimeoutError):
                if attempt == 2:
                    return 0, None
        return 0, None

    def say(self, ok, text):
        self.failed |= not ok
        print(("PASS " if ok else "FAIL ") + text, flush=True)

    def rows(self, path, who):
        status, data = self.get(path, who)
        if isinstance(data, dict):
            data = data.get("items", data.get("captures", data.get("scenes")))
        return status, data if isinstance(data, list) else []

    def places(self):
        status, places = self.rows("/scenes", "operator")
        self.say(status == 200, f"operator lists places: {status}, {len(places)} places")
        opened = Counter()
        named = 0
        for place in places:
            for tail in PLACE_READS:
                code, data = self.get(f"/scenes/{place['id']}{tail}", "operator")
                opened[tail or "/", code] += 1
                if tail == "/activity":
                    named += isinstance(data, dict) and isinstance(data.get("sensors"), list)
        for (tail, code), count in sorted(opened.items()):
            # /lod answers 404 for a place with no mesh yet.
            fine = code == 200 or (tail == "/lod" and code == 404)
            self.say(fine, f"operator opens every place {tail}: {code} x{count}")
        self.say(
            named == len(places), f"timeline names its cameras: {named} of {len(places)} places"
        )
        self.runs(places)
        status, captures = self.rows("/captures?limit=200", "operator")
        self.say(status == 200, f"operator lists uploads: {status}, {len(captures)} uploads")
        status, sites = self.rows("/sites", "operator")
        self.say(status == 200, f"operator lists sites: {status}, {len(sites)} sites")
        return captures

    def runs(self, places):
        """Where the modeling agent could run, per place. Starts nothing."""
        offers = Counter()
        for place in places:
            path = f"/scenes/{place['id']}/agent/options"
            status, data = self.get(path, "operator")
            for option in data.get("options", []) if isinstance(data, dict) else []:
                offers[option["route"], option["reason"] or "ready"] += 1
            stranger, _ = self.get(path, "none")
            if status != 200 or stranger != 401:
                self.say(False, f"agent options: owner {status}, stranger {stranger}")
        self.say(bool(offers), "agent runs offered to the owner")
        for (route, state), count in sorted(offers.items()):
            print(f"INFO agent route {route}: {state} x{count}", flush=True)
        # Counts only: which place is which stays out of a public log.
        made, ran = Counter(), Counter()
        for place in places:
            room = (
                "living room"
                if re.search(r"living|\bLR ?\d", place.get("name") or "", re.I)
                else "other"
            )
            status, data = self.get(f"/scenes/{place['id']}/agent", "operator")
            made[room, status, len((data or {}).get("versions") or [])] += 1
            status, data = self.rows(f"/scenes/{place['id']}/agent/runs", "operator")
            for run in data:
                ran[room, run.get("route"), run.get("status")] += 1
        for (room, status, count), n in sorted(made.items()):
            print(f"INFO {n} x {room} place: {count} agent versions ({status})", flush=True)
        print(f"INFO agent runs so far: {dict(ran)}", flush=True)
        status, model = self.get("/research/status", "operator")
        known = model.get("modelConfigured") if isinstance(model, dict) else None
        print(f"INFO the API has a Claude key: {known} ({status})", flush=True)

    def page(self, url):
        """(status, text), following redirects: these are public pages, asked with no key."""
        request = urllib.request.Request(url, headers={"User-Agent": "release-check"})
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return response.status, response.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as error:
            return error.code, ""
        except (urllib.error.URLError, TimeoutError):
            return 0, ""

    def site(self, base, paths, label):
        """Opens each page with its scripts; returns {path: (title, all the text it loaded)}."""
        seen = {}
        for path in paths:
            status, text = self.page(base + path)
            title = re.search(r"<title>(.*?)</title>", text, re.S)
            scripts = re.findall(r'<script[^>]+src="(/[^"]+)"', text)
            loaded = [self.page(base + src) for src in scripts]
            served = [code for code, _ in loaded]
            self.say(
                status == 200 and title is not None and set(served) <= {200},
                f"{label} {path}: {status}, title {title and title[1].strip()!r}, scripts {served}",
            )
            seen[path] = (title and title[1], text + "".join(body for _, body in loaded))
        return seen

    def moved(self, url):
        """(status, Location) of one answer, not followed."""
        request = urllib.request.Request(url, headers={"User-Agent": "release-check"})
        try:
            with self.opener.open(request, timeout=60) as response:
                return response.status, ""
        except urllib.error.HTTPError as error:
            return error.code, error.headers.get("Location", "")
        except (urllib.error.URLError, TimeoutError):
            return 0, ""

    def globe(self, base, globe, pages):
        self.say(pages["/"][0] == pages["/scene"][0], "page / is the list of places")
        for path, (_, text) in pages.items():
            link = GLOBE_LINK.search(text)
            self.say(not link, f"page {path} names no globe page: {link and link[0]}")
        for path in MOVED:
            for old in (path, path + ".html"):
                # No "#" in the answer, so a browser keeps the link's own.
                got = self.moved(base + old)
                self.say(got == (302, globe + path), f"old link {old}: {got[0]} to {got[1]}")
        self.site(globe, ("/", *MOVED), "globe page")
        request = urllib.request.Request(
            self.base + "/captures",
            method="OPTIONS",
            headers={
                "Origin": globe,
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "authorization",
            },
        )
        try:
            with self.opener.open(request, timeout=60) as response:
                allowed = response.headers.get("Access-Control-Allow-Origin")
        except (urllib.error.URLError, TimeoutError):
            allowed = None
        self.say(allowed == globe, f"the API answers the globe site: {allowed}")

    def web(self, base, globe):
        self.globe(base, globe, self.site(base, PAGES, "page"))
        for path, want in (("/reports", 401), ("/me", 401), ("/health", 200)):
            status, _ = self.get(path, "none")
            self.say(status == want, f"none key {path}: {status}")
        # Customer sign-in is forwarded by the website itself (functions/neon-auth/).
        status, text = self.page(base + "/neon-auth/get-session")
        self.say(status == 200 and text.strip() == "null", f"signed-out session: {status}")
        status, _ = self.page(base + "/neon-auth/ok")
        self.say(status == 404, f"sign-in forwards nothing else: {status}")

    def sim(self):
        _, places = self.rows("/scenes", "operator")
        waiting, seen = [place["id"] for place in places], Counter()
        # A conversion takes seconds to a few minutes once the worker is awake.
        deadline = time.monotonic() + SIM_WAIT_S
        while waiting:
            pending = []
            for place in waiting:
                status, data = self.get(f"/scenes/{place}/sim/manifest", "operator")
                code = (data or {}).get("code", "") if status != 200 else "ready"
                if code == "sim_pending":
                    pending.append(place)
                else:
                    seen[f"{status} {code}".strip()] += 1
            waiting = pending
            if not waiting or time.monotonic() > deadline:
                break
            time.sleep(SIM_POLL_S)
        seen["still converting"] += len(waiting)
        self.say(seen["200 ready"] > 0, f"robot physics of {len(places)} places: {dict(+seen)}")

    def draw(self):
        """Who is offered Draw this view, and the money left today. Starts nothing."""
        _, places = self.rows("/scenes", "operator")
        seen, shut = Counter(), Counter()
        for place in places:
            path = f"/scenes/{place['id']}/draw/status"
            status, data = self.get(path, "operator")
            data = data if status == 200 and isinstance(data, dict) else {}
            left = data.get("remainingByModelUsd") or {}
            offer = " ".join(f"{m} ${left.get(m, 0):.2f}" for m in data.get("models", []))
            seen[f"{status} {offer}".strip()] += 1
            for who in ("none", "phone"):
                shut[who, self.get(path, who)[0]] += 1
        offered = bool(seen) and all(key.startswith("200 w") for key in seen)
        self.say(offered, f"owner is offered drawing: {dict(seen)}")
        for (who, code), count in sorted(shut.items()):
            self.say(code in (401, 403, 404), f"{who} key, drawing: {code} x{count}")

    def model(self, path):
        """(status, bytes) of one whole file."""
        request = urllib.request.Request(self.base + path)
        request.add_header("Authorization", "Bearer " + self.keys["operator"])
        try:
            with self.opener.open(request, timeout=120) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, b""
        except (OSError, http.client.HTTPException):
            return 0, b""

    def models(self):
        _, places = self.rows("/scenes", "operator")
        seen, size, digest = Counter(), 0, hashlib.sha256()
        for place in sorted(places, key=lambda p: p["id"]):
            status, data = self.get(f"/scenes/{place['id']}/snapshot", "operator")
            if status != 200:
                seen[f"place {status}"] += 1
                continue
            shown = [e["version"] for e in data["elements"] if e.get("class") == "mesh-lod"]
            for version in sorted(shown):
                status, content = self.model(f"/scenes/{place['id']}/previews/{version}")
                # A GLB's header states its own length.
                whole = content[:4] == b"glTF" and int.from_bytes(content[8:12], "little") == len(
                    content
                )
                seen["whole" if status == 200 and whole else f"broken {status}"] += 1
                size += len(content)
                digest.update(hashlib.sha256(content).digest())
        self.say(
            set(seen) == {"whole"},
            f"models shown: {dict(seen)}, {size / 1e6:.1f} MB, checksum {digest.hexdigest()[:16]}",
        )

    def access(self, captures):
        for who in ("none", "made-up"):
            for path in SHUT:
                status, _ = self.get(path, who)
                self.say(status == 401, f"{who} key {path}: {status}")
        phone = {"X-Hex-Phone-Instance": str(uuid.uuid4())}
        status, _ = self.get("/places/phone/history", "phone", body={}, headers=phone)
        self.say(status == 200, f"phone key opens its history: {status}")
        # Knowing an exact id opens nothing: real ids are in this repository's history.
        sites = self.rows("/sites", "operator")[1]
        by_id = {
            f"uploads {tail or '/'}": [f"/captures/{c['id']}{tail}" for c in captures]
            for tail in ("", "/model.glb", "/splat.ply")
        }
        by_id["sites /"] = [f"/sites/{site['id']}" for site in sites]
        self.refused("none", by_id, {401})
        for tail in ("", "/model.glb", "/splat.ply"):
            seen = Counter(
                self.get(f"/captures/{c['id']}{tail}", "phone")[0] for c in captures[:40]
            )
            # An upload with no finished build of that kind answers 404 or 409.
            allowed = {200, 302, 303, 307, 404, 409}
            if not tail:
                # This check is a new phone: another phone's upload answers 404 and one
                # no phone made answers 401 (services/phone_access.py).
                allowed = {200, 401, 404}
            fine = set(seen) <= allowed and (tail or 200 in seen)
            self.say(
                bool(fine),
                f"phone key reads uploads {tail or '/'}: {dict(sorted(seen.items()))}",
            )
        # Last: past ten wrong keys the API answers this address 429 before it looks at the
        # key (services/ratelimit.py), which would refuse the phone reads above too.
        self.refused("made-up", by_id, {401, 429})

    def refused(self, who, by_id, answers):
        for what, paths in by_id.items():
            seen = Counter(self.get(path, who)[0] for path in paths)
            self.say(set(seen) <= answers, f"{who} key by exact id, {what}: {dict(seen)}")


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", required=True)
    parser.add_argument(
        "--check", choices=("before", "access", "web", "sim", "models", "draw"), required=True
    )
    parser.add_argument("--web", default=WEB)
    parser.add_argument("--globe", default=GLOBE)
    args = parser.parse_args(argv)
    operator, phone = (
        os.environ.get("API_WRITE_TOKEN"),
        os.environ.get("PHONE_API_TOKEN"),
    )
    if not operator or not phone:
        print("FAIL API_WRITE_TOKEN and PHONE_API_TOKEN are required")
        return 1
    release = Release(args.api, operator, phone)
    if args.check == "web":
        release.web(args.web, args.globe)
        return int(release.failed)
    if args.check == "sim":
        release.sim()
        return int(release.failed)
    if args.check == "draw":
        release.draw()
        return int(release.failed)
    if args.check == "models":
        release.models()
        return int(release.failed)
    captures = release.places()
    if args.check == "access":
        release.access(captures)
    return int(release.failed)


if __name__ == "__main__":
    sys.exit(main())
