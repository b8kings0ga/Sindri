import json
import hashlib
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE_INPUTS = ROOT / "projects" / "electronic-standing-desk" / "inputs"


class DemoInterfaceSyncTest(unittest.TestCase):
    def test_one_shared_interface_change_updates_structure_printing_electronics_and_fem(self):
        with tempfile.TemporaryDirectory(prefix=".sindri-integration-", dir=ROOT) as temporary:
            root = Path(temporary)
            inputs = root / "inputs"
            shutil.copytree(SOURCE_INPUTS, inputs)
            interfaces_path = inputs / "interfaces.json"
            interfaces = json.loads(interfaces_path.read_text())
            interfaces.update({
                "width_mm": 1500,
                "column_spacing_mm": 1200,
                "controller_pcb_width_mm": 160,
                "motor_body_width_mm": 60,
            })
            interfaces_path.write_text(json.dumps(interfaces))

            structure_out = root / "structure"
            cad_out = root / "cad"
            printing_out = root / "printing"
            electronics_out = root / "electronics"
            subprocess.run([
                "uv", "run", "--project", str(ROOT / "modules" / "structure-planning"), "sindri-structure", "optimize-assembly",
                str(inputs / "structure.yaml"), "--out", str(structure_out),
            ], cwd=ROOT, check=True, capture_output=True)
            printing_spec = json.loads((inputs / "printing.json").read_text())
            source = ROOT / "projects" / "electronic-standing-desk" / "model.py"
            cad_input = root / "cad-input.json"
            cad_input.write_text(json.dumps({
                "schemaVersion": 1,
                "source": str(source),
                "sourceSha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                "parametersFile": str(interfaces_path),
                "parts": [
                    {
                        "id": item["id"],
                        "quantity": item["quantity"],
                        "interface": item["interface"],
                        "notes": [],
                    }
                    for item in printing_spec["parts"]
                ],
                "lockedAssets": [],
                "mesh": {"linearDeflection": 0.02, "angularDeflection": 0.05},
            }))
            subprocess.run([
                "uv", "run", "--project", str(ROOT / "modules" / "cad"), "python",
                str(ROOT / "modules" / "cad" / "cad_tool.py"), "generate",
                str(cad_input), "--out", str(cad_out),
            ], cwd=ROOT, check=True, capture_output=True)
            subprocess.run([
                "uv", "run", "--project", str(ROOT / "modules" / "3d-printing"), "python",
                str(ROOT / "modules" / "3d-printing" / "scripts" / "package_print.py"),
                str(inputs / "printing.json"), "--cad-manifest", str(cad_out / "cad-manifest.json"),
                "--out", str(printing_out),
            ], cwd=ROOT, check=True, capture_output=True)
            subprocess.run([
                "npm", "run", "--silent", "sindri", "--", "tool", "run", "engineering.electronics-planning", "generate", "--",
                str(inputs / "electronics" / "design.json"), "--out", str(electronics_out),
            ], cwd=ROOT, check=True, capture_output=True)

            structure = json.loads((structure_out / "plan.json").read_text())
            structure_by_id = {item["id"]: item for item in structure["components"]}
            printing = json.loads((printing_out / "kit.json").read_text())
            printing_by_id = {item["id"]: item for item in printing["parts"]}
            electronics = json.loads((electronics_out / "plan.json").read_text())
            fem = (structure_out / "fem-input.yaml").read_text()

            self.assertEqual(structure_by_id["desktop"]["geometry"]["extents_mm"][0], 1500)
            self.assertEqual(structure_by_id["left-column-outer"]["geometry"]["center_mm"][0], -600)
            self.assertEqual(structure_by_id["controller-enclosure"]["geometry"]["extents_mm"][0], 176)
            self.assertEqual(structure_by_id["left-motor-cover"]["geometry"]["extents_mm"][0], 76)
            self.assertEqual(printing_by_id["controller-enclosure"]["bbox"]["max"][0] - printing_by_id["controller-enclosure"]["bbox"]["min"][0], 176)
            self.assertEqual(printing_by_id["motor-cover"]["bbox"]["max"][0] - printing_by_id["motor-cover"]["bbox"]["min"][0], 76)
            self.assertEqual(electronics["mechanical_interfaces"]["controller_pcb_width_mm"], 160)
            self.assertIn("x_mm: -600.0", fem)
            self.assertIn("1500 x 700 mm desktop", fem)


if __name__ == "__main__":
    unittest.main()
