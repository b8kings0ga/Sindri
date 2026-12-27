import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class GenerateTest(unittest.TestCase):
    GENERATOR = [sys.executable, "-I", "-S", "generate.py"]
    SPEC = Path(__file__).resolve().parents[3] / "projects" / "electronic-standing-desk" / "inputs" / "electronics" / "design.json"
    PHOTO_FRAME_SPEC = Path(__file__).resolve().parents[3] / "projects" / "smart-photo-frame" / "inputs" / "electronics" / "design.json"

    def test_generates_complete_hashed_circuit_package(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "out"
            result = subprocess.run([*self.GENERATOR, str(self.SPEC), "--out", str(output)], check=True, capture_output=True, text=True)
            self.assertIn('"status": "DESIGNED_UNVERIFIED"', result.stdout)
            bom = json.loads((output / "bom.json").read_text())
            diagram = json.loads((output / "diagram.json").read_text())
            validation = json.loads((output / "validation.json").read_text())
            plan = json.loads((output / "plan.json").read_text())
            bundle = json.loads((output / "electronics-kit.json").read_text())
            asset_lock = json.loads((output / "asset-lock.json").read_text())
            component_catalog = json.loads((output / "component-catalog.json").read_text())
            viewer = json.loads((output / "electronics-viewer.json").read_text())
            self.assertEqual(len(bom["categories"]), 10)
            self.assertGreaterEqual(len(bom["components"]), 30)
            self.assertGreaterEqual(len(diagram["parts"]), 18)
            self.assertGreaterEqual(len(diagram["connections"]), 50)
            self.assertTrue(validation["checks"]["all_connections_declared"])
            self.assertFalse(validation["checks"]["prototype_tested"])
            self.assertEqual(plan["mechanical_interfaces"]["controller_pcb_width_mm"], 150)
            self.assertEqual(plan["mechanical_interfaces"]["motor_body_width_mm"], 57)
            self.assertEqual(len(component_catalog["components"]), 23)
            self.assertTrue(all(item["appearance"].startswith("component-assets/") for item in component_catalog["components"]))
            tmc = next(item for item in component_catalog["components"] if item["used_by_bom"] == ["U6-U7"])
            self.assertEqual(tmc["ref"], "analog-devices.tmc5160a-ta@1.0.1")
            self.assertEqual(tmc["appearance_view"], "orthographic-top")
            self.assertEqual(len(asset_lock["assets"]), 23)
            self.assertEqual(asset_lock["instances"]["estop"], "schneider.xb4bs84425@1.0.1")
            self.assertEqual(asset_lock["instances"]["limit_l_up"], "omron.d2vw-01l1a-1m@1.0.2")
            self.assertEqual(set(viewer["viewer"]["instances"]), {
                "limit_l_up", "limit_l_dn", "limit_r_up", "limit_r_dn", "estop"
            })
            self.assertEqual(viewer["viewer"]["instanceSizes"]["estop"], {"width": 110, "height": 90})
            self.assertIn(["ctrl:LIM_L_UP", "limit_l_up:COM", "yellow", []], diagram["connections"])
            self.assertIn(["ctrl:ESTOP", "estop:NC1", "red", []], diagram["connections"])
            self.assertEqual(len([item for item in bom["components"] if item["asset_ref"]]), 21)
            self.assertEqual(len([item for item in bom["components"] if item["asset_status"] == "MISSING_ASSET"]), 11)
            for record in bundle["files"]:
                file = output / record["path"]
                self.assertEqual(file.stat().st_size, record["bytes"])
                self.assertEqual(hashlib.sha256(file.read_bytes()).hexdigest(), record["sha256"])

    def test_generation_replaces_stale_output_atomically(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "out"
            output.mkdir()
            (output / "stale.txt").write_text("stale")
            subprocess.run([*self.GENERATOR, str(self.SPEC), "--out", str(output)], check=True)
            self.assertFalse((output / "stale.txt").exists())
            self.assertTrue((output / "electronics-kit.json").is_file())

    def test_preserves_specification_only_bom_lines_without_inventing_assets(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "out"
            subprocess.run(
                [*self.GENERATOR, str(self.PHOTO_FRAME_SPEC), "--out", str(output)],
                check=True,
                capture_output=True,
                text=True,
            )
            components = json.loads((output / "bom.json").read_text())["components"]
            specification_only = [item for item in components if item["asset_status"] == "SPECIFICATION_ONLY"]
            viewer = json.loads((output / "electronics-viewer.json").read_text())["viewer"]
            self.assertEqual(len(specification_only), 9)
            self.assertTrue(all(item["asset_ref"] is None for item in specification_only))
            self.assertTrue(all(item["manufacturer"] is None and item["mpn"] is None for item in specification_only))
            self.assertFalse(any(item["asset_status"] == "MISSING_ASSET" for item in components))
            self.assertEqual(viewer["placement"]["coordinateSystem"]["width"], 274.118)
            self.assertEqual(len(viewer["placement"]["display"]["mountPoints"]), 8)
            self.assertEqual(len(viewer["placement"]["points"]), 9)


if __name__ == "__main__":
    unittest.main()
