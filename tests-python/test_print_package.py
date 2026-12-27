from __future__ import annotations

import importlib.util
import json
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "modules" / "3d-printing" / "scripts" / "package_print.py"
SPEC = importlib.util.spec_from_file_location("sindri_package_print", SCRIPT)
assert SPEC and SPEC.loader
package_print = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(package_print)


class PrintPackageTests(unittest.TestCase):
    @staticmethod
    def write_bambu_project(path: Path, *, assigned_ids: tuple[int, ...] = (1, 2, 3)) -> None:
        object_entries = "".join(
            f'''<object id="{object_id}">
              <metadata key="name" value="clip-{object_id:03d}.stl"/>
              <part id="{object_id + 10}"><metadata key="name" value="clip-{object_id:03d}.stl"/></part>
            </object>'''
            for object_id in (1, 2, 3)
        )
        first_plate_ids = assigned_ids[:2]
        second_plate_ids = assigned_ids[2:]

        def plate_xml(index: int, object_ids: tuple[int, ...]) -> str:
            instances = "".join(
                f'''<model_instance>
                  <metadata key="object_id" value="{object_id}"/>
                  <metadata key="instance_id" value="0"/>
                </model_instance>'''
                for object_id in object_ids
            )
            return f'''<plate><metadata key="plater_id" value="{index}"/>{instances}</plate>'''

        slice_plates = []
        for index, object_ids, seconds, grams in (
            (1, first_plate_ids, 12.4, 1.2),
            (2, second_plate_ids, 7.6, 0.8),
        ):
            if not object_ids:
                continue
            objects = "".join(
                f'<object name="clip-{object_id:03d}.stl" skipped="false"/>'
                for object_id in object_ids
            )
            slice_plates.append(
                f'''<plate>
                  <metadata key="index" value="{index}"/>
                  <metadata key="prediction" value="{seconds}"/>
                  <metadata key="weight" value="{grams}"/>
                  {objects}
                  <filament used_g="{grams}"/>
                </plate>'''
            )

        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr(
                "3D/3dmodel.model",
                """<?xml version="1.0" encoding="UTF-8"?>
                <model xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">
                  <build><item objectid="1"/><item objectid="2"/><item objectid="3"/></build>
                </model>""",
            )
            archive.writestr(
                "Metadata/model_settings.config",
                f'''<?xml version="1.0" encoding="UTF-8"?>
                <config>{object_entries}{plate_xml(1, first_plate_ids)}{plate_xml(2, second_plate_ids) if second_plate_ids else ""}</config>''',
            )
            archive.writestr(
                "Metadata/slice_info.config",
                f'''<?xml version="1.0" encoding="UTF-8"?><config>{"".join(slice_plates)}</config>''',
            )

    def test_bambu_project_expands_quantities_and_aggregates_all_plates(self) -> None:
        with tempfile.TemporaryDirectory(prefix="sindri-print-package-test-") as temporary_name:
            temporary = Path(temporary_name)
            runtime_files = [temporary / name for name in ("studio", "machine.json", "process.json", "filament.json")]
            for file in runtime_files:
                file.write_text("{}", encoding="utf-8")
            source = temporary / "part.stl"
            source.write_bytes(b"stl")
            target = temporary / "out" / "print-kit.3mf"

            def fake_run(argv, **_kwargs):
                output_dir = Path(argv[argv.index("--outputdir") + 1])
                export_name = argv[argv.index("--export-3mf") + 1]
                self.write_bambu_project(output_dir / export_name)
                (output_dir / "result.json").write_text(
                    json.dumps(
                        {
                            "return_code": 0,
                            "sliced_plates": [
                                {"total_predication": 12.4, "warning_message": "", "objects": [{"name": "clip-001.stl"}, {"name": "clip-002.stl"}], "filaments": [{"total_used_g": 1.2}]},
                                {"total_predication": 7.6, "warning_message": "", "objects": [{"name": "clip-003.stl"}], "filaments": [{"total_used_g": 0.8}]},
                            ],
                        }
                    ),
                    encoding="utf-8",
                )
                stl_inputs = [value for value in argv if str(value).endswith(".stl")]
                self.assertEqual(len(stl_inputs), 3)
                return subprocess.CompletedProcess(argv, 0, "", "")

            with patch.object(package_print, "bambu_runtime", return_value=tuple(runtime_files)), patch.object(package_print.subprocess, "run", side_effect=fake_run):
                result = package_print.build_bambu_project(
                    [{"id": "clip", "quantity": 3, "stl": source}],
                    target,
                )

            self.assertTrue(result["valid"])
            self.assertEqual(result["plateCount"], 2)
            self.assertEqual(result["objectCount"], 3)
            self.assertEqual(result["expectedObjectCount"], 3)
            self.assertEqual(result["assignedObjectCount"], 3)
            self.assertEqual(result["slicedObjectCount"], 3)
            self.assertEqual(result["unassignedObjectCount"], 0)
            self.assertEqual(result["unassignedInstances"], [])
            self.assertEqual(result["estimatedTimeSeconds"], 20)
            self.assertEqual(result["estimatedFilamentGrams"], 2.0)
            self.assertEqual(
                result["plates"],
                [
                    {
                        "index": 1,
                        "objectCount": 2,
                        "slicedObjectCount": 2,
                        "instanceNames": ["clip-001.stl", "clip-002.stl"],
                        "parts": [{"id": "clip", "quantity": 2, "instances": ["clip-001.stl", "clip-002.stl"]}],
                        "estimatedTimeSeconds": 12,
                        "estimatedFilamentGrams": 1.2,
                    },
                    {
                        "index": 2,
                        "objectCount": 1,
                        "slicedObjectCount": 1,
                        "instanceNames": ["clip-003.stl"],
                        "parts": [{"id": "clip", "quantity": 1, "instances": ["clip-003.stl"]}],
                        "estimatedTimeSeconds": 8,
                        "estimatedFilamentGrams": 0.8,
                    },
                ],
            )
            self.assertEqual(package_print.bambu_project_object_count(target), 3)

    def test_bambu_project_rejects_build_instance_not_assigned_to_a_plate(self) -> None:
        with tempfile.TemporaryDirectory(prefix="sindri-print-package-unassigned-test-") as temporary_name:
            temporary = Path(temporary_name)
            runtime_files = [temporary / name for name in ("studio", "machine.json", "process.json", "filament.json")]
            for file in runtime_files:
                file.write_text("{}", encoding="utf-8")
            source = temporary / "part.stl"
            source.write_bytes(b"stl")
            target = temporary / "out" / "print-kit.3mf"

            def fake_run(argv, **_kwargs):
                output_dir = Path(argv[argv.index("--outputdir") + 1])
                export_name = argv[argv.index("--export-3mf") + 1]
                self.write_bambu_project(output_dir / export_name, assigned_ids=(1, 2))
                (output_dir / "result.json").write_text(
                    json.dumps(
                        {
                            "return_code": 0,
                            "sliced_plates": [
                                {
                                    "total_predication": 12.4,
                                    "warning_message": "",
                                    "objects": [{"name": "clip-001.stl"}, {"name": "clip-002.stl"}],
                                    "filaments": [{"total_used_g": 1.2}],
                                }
                            ],
                        }
                    ),
                    encoding="utf-8",
                )
                return subprocess.CompletedProcess(argv, 0, "", "")

            with patch.object(package_print, "bambu_runtime", return_value=tuple(runtime_files)), patch.object(
                package_print.subprocess, "run", side_effect=fake_run
            ):
                result = package_print.build_bambu_project(
                    [{"id": "clip", "quantity": 3, "stl": source}],
                    target,
                )

            self.assertFalse(result["valid"])
            self.assertEqual(result["status"], "FAILED")
            self.assertEqual(result["objectCount"], 3)
            self.assertEqual(result["assignedObjectCount"], 2)
            self.assertEqual(result["slicedObjectCount"], 2)
            self.assertEqual(result["unassignedObjectCount"], 1)
            self.assertEqual(result["unassignedInstances"], ["clip-003.stl"])
            self.assertIn("not assigned to a plate", result["reason"])
            self.assertIn("clip-003.stl", result["warnings"][0])
            self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
