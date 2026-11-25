from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "build_hcload_gbxml.py"
SPEC = importlib.util.spec_from_file_location("build_hcload_gbxml", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
generator = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(generator)
NS = generator.NS


def q(tag: str) -> str:
    return f"{{{NS}}}{tag}"


def child(parent: ET.Element, tag: str) -> ET.Element:
    result = parent.find(q(tag))
    if result is None:
        raise AssertionError(f"missing {tag}")
    return result


def loop_points(parent: ET.Element) -> list[tuple[float, float, float]]:
    loop = parent if parent.tag == q("PolyLoop") else child(parent, "PolyLoop")
    points = []
    for cartesian in loop.findall(q("CartesianPoint")):
        coordinates = [float(item.text) for item in cartesian.findall(q("Coordinate"))]
        assert len(coordinates) == 3
        points.append(tuple(coordinates))
    return points


def signed_normal(points: list[tuple[float, float, float]]) -> tuple[float, float, float]:
    # Newell's method works for every planar loop in these rectangular fixtures.
    x = sum((a[1] - b[1]) * (a[2] + b[2]) for a, b in zip(points, points[1:] + points[:1]))
    y = sum((a[2] - b[2]) * (a[0] + b[0]) for a, b in zip(points, points[1:] + points[:1]))
    z = sum((a[0] - b[0]) * (a[1] + b[1]) for a, b in zip(points, points[1:] + points[:1]))
    return x, y, z


class GeneratorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.data = json.loads((REPO / "examples" / "single_room.json").read_text(encoding="utf-8"))

    def test_example_layout_geometry_and_thermal_values(self) -> None:
        data = generator.validate_model(copy.deepcopy(self.data))
        root = generator.build_xml(data)
        stats = generator.validate_xml(root)
        self.assertEqual(stats["rooms"], 1)
        self.assertEqual(stats["surfaces"], 6)
        self.assertEqual(stats["openings"], 1)
        self.assertEqual(stats["constructions"], 3)
        self.assertEqual(stats["materials"], 11)

        campus = child(root, "Campus")
        self.assertEqual(sum(item.tag == q("Surface") for item in list(campus)), 6)
        building = next(item for item in campus if item.tag == q("Building"))
        self.assertFalse(any(item.tag == q("Surface") for item in list(building)))

        space = next(item for item in root.iter(q("Space")))
        self.assertEqual(child(space, "Area").text, "20.000000")
        self.assertEqual(child(space, "Volume").text, "60.000000")
        self.assertEqual(child(space, "PeopleNumber").text, "2.0")

        expected_walls = {
            "space-1001-wall-south": ("5.000000", "3.000000", "180.000000"),
            "space-1001-wall-east": ("4.000000", "3.000000", "90.000000"),
            "space-1001-wall-north": ("5.000000", "3.000000", "0.000000"),
            "space-1001-wall-west": ("4.000000", "3.000000", "270.000000"),
        }
        surfaces = {item.attrib["id"]: item for item in root.iter(q("Surface"))}
        for surface_id, (width, height, azimuth) in expected_walls.items():
            rectangle = child(surfaces[surface_id], "RectangularGeometry")
            self.assertEqual(child(rectangle, "Width").text, width)
            self.assertEqual(child(rectangle, "Height").text, height)
            self.assertEqual(child(rectangle, "Azimuth").text, azimuth)
        self.assertEqual(surfaces["space-1001-floor"].attrib["surfaceType"], "SlabOnGrade")
        self.assertEqual(surfaces["space-1001-roof"].attrib["surfaceType"], "Roof")

        constructions = {item.attrib["id"]: item for item in root.iter(q("Construction"))}
        self.assertEqual(child(constructions["construction-wall"], "U-value").text, "0.46")
        self.assertEqual(child(constructions["construction-roof"], "U-value").text, "0.45")
        materials = {item.attrib["id"]: item for item in root.iter(q("Material"))}
        self.assertEqual(child(materials["mat-eps-wall"], "Thickness").text, "0.07")
        for day in root.iter(q("DaySchedule")):
            self.assertEqual(len(list(day)), 24)

    def test_surface_boundaries_and_closed_shell_have_outward_normals(self) -> None:
        root = generator.build_xml(generator.validate_model(copy.deepcopy(self.data)))
        surfaces = {item.attrib["id"]: item for item in root.iter(q("Surface"))}
        expected = {
            "space-1001-wall-south": (0, -1, 0),
            "space-1001-wall-east": (1, 0, 0),
            "space-1001-wall-north": (0, 1, 0),
            "space-1001-wall-west": (-1, 0, 0),
            "space-1001-roof": (0, 0, 1),
            "space-1001-floor": (0, 0, -1),
        }
        for surface_id, direction in expected.items():
            normal = signed_normal(loop_points(child(surfaces[surface_id], "PlanarGeometry")))
            for actual, axis in zip(normal, direction):
                if axis:
                    self.assertEqual(actual > 0, axis > 0, f"{surface_id} normal={normal}")
                    self.assertAlmostEqual(abs(actual), abs(normal[0]) + abs(normal[1]) + abs(normal[2]))

        space = next(root.iter(q("Space")))
        self.assertGreater(signed_normal(loop_points(child(space, "PlanarGeometry")))[2], 0)
        boundaries = {item.attrib["surfaceIdRef"]: item for item in space.findall(q("SpaceBoundary"))}
        for surface_id in expected:
            self.assertEqual(
                loop_points(child(boundaries[surface_id], "PlanarGeometry")),
                loop_points(child(surfaces[surface_id], "PlanarGeometry")),
            )
        shell_loops = list(space.find(q("ShellGeometry")).find(q("ClosedShell")))
        self.assertGreater(signed_normal(loop_points(shell_loops[-2]))[2], 0, "roof shell normal")
        self.assertLess(signed_normal(loop_points(shell_loops[-1]))[2], 0, "floor shell normal")
        opening = next(root.iter(q("Opening")))
        self.assertLess(signed_normal(loop_points(child(opening, "PlanarGeometry")))[1], 0)

    def test_changed_json_changes_geometry_and_parameters(self) -> None:
        changed = copy.deepcopy(self.data)
        room = changed["rooms"][0]
        room.update({"width": 6.0, "depth": 4.5, "height": 3.2})
        room["people"]["count"] = 3
        changed["constructions"][0]["u_value"] = 0.5
        root = generator.build_xml(generator.validate_model(changed))
        space = next(root.iter(q("Space")))
        self.assertEqual(child(space, "Area").text, "27.000000")
        self.assertEqual(child(space, "Volume").text, "86.400000")
        self.assertEqual(child(space, "PeopleNumber").text, "3")
        construction = next(item for item in root.iter(q("Construction")) if item.attrib["id"] == "construction-wall")
        self.assertEqual(child(construction, "U-value").text, "0.5")
        roof = next(item for item in root.iter(q("Surface")) if item.attrib["id"] == "space-1001-roof")
        rectangle = child(roof, "RectangularGeometry")
        self.assertEqual(child(rectangle, "Width").text, "6.000000")
        self.assertEqual(child(rectangle, "Height").text, "4.500000")

    def test_opening_outside_wall_is_rejected(self) -> None:
        changed = copy.deepcopy(self.data)
        changed["rooms"][0]["openings"][0]["offset"] = 4.0
        with self.assertRaisesRegex(generator.ModelError, "beyond the south wall"):
            generator.validate_model(changed)

    def test_unknown_construction_reference_is_rejected(self) -> None:
        changed = copy.deepcopy(self.data)
        changed["rooms"][0]["exterior_walls"]["south"] = "missing-construction"
        with self.assertRaisesRegex(generator.ModelError, "unknown construction"):
            generator.validate_model(changed)

    def test_global_duplicate_xml_id_is_rejected(self) -> None:
        changed = copy.deepcopy(self.data)
        changed["window_types"][0]["id"] = "schedule-people"
        changed["rooms"][0]["openings"][0]["window_type"] = "schedule-people"
        root = generator.build_xml(generator.validate_model(changed))
        with self.assertRaisesRegex(generator.ModelError, "duplicate XML id"):
            generator.validate_xml(root)

    def test_schedule_must_have_24_values(self) -> None:
        changed = copy.deepcopy(self.data)
        changed["schedules"][0]["values"] = [0] * 23
        with self.assertRaisesRegex(generator.ModelError, "exactly 24"):
            generator.validate_model(changed)

    def test_source_at_legacy_temp_path_is_never_moved_or_overwritten(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "room.xml"
            source = destination.with_name(destination.name + ".tmp")
            source.write_text(json.dumps(self.data, ensure_ascii=False), encoding="utf-8")
            original = source.read_bytes()
            generator.generate(source, destination)
            self.assertEqual(source.read_bytes(), original)
            self.assertEqual(json.loads(source.read_text(encoding="utf-8"))["schema_version"], 1)
            self.assertEqual(ET.parse(destination).getroot().tag, q("gbXML"))

    def test_generate_is_deterministic_and_protects_existing_output(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "room.xml"
            with tempfile.NamedTemporaryFile("w", suffix=".json", encoding="utf-8", delete=False) as handle:
                json.dump(self.data, handle, ensure_ascii=False)
                source = Path(handle.name)
            try:
                first = generator.generate(source, destination)
                first_bytes = destination.read_bytes()
                with self.assertRaises(FileExistsError):
                    generator.generate(source, destination)
                second = generator.generate(source, destination, force=True)
                self.assertEqual(first, second)
                self.assertEqual(first_bytes, destination.read_bytes())
                self.assertEqual(generator.validate_xml(ET.parse(destination).getroot()), first)
            finally:
                source.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
