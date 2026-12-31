"""Check the generated Info.plist inputs and shared appearance without an SDK."""
from pathlib import Path
import unittest

import yaml

IOS = Path(__file__).resolve().parents[1]
APP = IOS / "App"


class StyleTests(unittest.TestCase):
    def test_dynamic_fonts_are_bundled_by_postscript_name(self):
        target = yaml.safe_load((IOS / "project.yml").read_text())["targets"]["Hex"]
        fonts = target["info"]["properties"]["UIAppFonts"]
        self.assertEqual(sorted(fonts), sorted(p.name for p in (APP / "Fonts").glob("*.ttf")))
        self.assertEqual(len(fonts), 2)
        style = (APP / "HexStyle.swift").read_text()
        for name in fonts:
            postscript = Path(name).stem
            self.assertIn(postscript.encode("utf-16-be"), (APP / "Fonts" / name).read_bytes())
            self.assertIn(f'"{postscript}"', style)
        self.assertIn("relativeTo: size.style", style)
        self.assertIn("instrument(size).monospacedDigit()", style)
        self.assertIn("SIL OPEN FONT LICENSE", (APP / "Fonts/OFL-InstrumentSans.txt").read_text())

    def test_phone_palette_and_recording_state(self):
        style = (APP / "HexStyle.swift").read_text()
        for name, rgb in zip(("bg", "up", "line", "ink", "mute", "live", "rec"),
                             ("0e0f0f", "191b1b", "2d3030", "f5f4f0", "a7aca8", "3fd0c9", "ff4d4d")):
            self.assertIn(f"let {name} = rgb(0x{rgb})", style)
        scan = (APP / "ScanStyle.swift").read_text()
        self.assertIn("Circle().fill(HexStyle.live)", scan)
        stop, idle = scan.split("if stopping {")[1].split("} else {", 1)
        self.assertIn("fill(HexStyle.rec)", stop)
        self.assertIn("Circle().fill(HexStyle.ink)", idle)
        self.assertNotIn("HexStyle.rec", idle)

    def test_drone_uses_shared_controls_without_launching_at_startup(self):
        apple = APP / "Drone/Apple"
        self.assertFalse((apple / "DebugEntry.m").exists())
        self.assertEqual(sorted(APP.rglob("*.ttf")), sorted((APP / "Fonts").glob("*.ttf")))
        camera = (APP / "CameraScreen.swift").read_text()
        self.assertEqual(camera.count('accessibilityIdentifier("home.drone")'), 1)
        self.assertIn('DroneEntry.cameraAction(available: { idleForDrone }, open: openDrone)', camera)
        self.assertIn('Button(action: open) { TextPill(title: "Drone", solid: false) }', camera)
        for name in ("DroneScreen", "MissionPreview"):
            screen = (apple / f"{name}.swift").read_text()
            for component in ("SimulatedTag()", "FlightReadout(", "FlightStopLabel()"):
                self.assertIn(component, screen)
        for name in ("MissionLive", "MissionQuestion"):
            self.assertIn("FlightQuestionCard(", (apple / f"{name}.swift").read_text())
