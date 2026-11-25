from __future__ import annotations

import importlib.util
from pathlib import Path
import tempfile
import unittest
import xml.etree.ElementTree as ET

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "scripts" / "fix_gbxml_for_hcload.py"
SPEC = importlib.util.spec_from_file_location("fix_gbxml_for_hcload", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
fixer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(fixer)
NS = fixer.NS


def q(tag: str) -> str:
    return f"{{{NS}}}{tag}"


class FixerTests(unittest.TestCase):
    def test_existing_destination_is_preserved_without_force(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "existing.xml"
            destination.write_bytes(b"KEEP ORIGINAL")
            with self.assertRaises(FileExistsError):
                fixer.convert(REPO / "examples" / "single_room.xml", destination)
            self.assertEqual(destination.read_bytes(), b"KEEP ORIGINAL")

    def test_failed_forced_conversion_preserves_existing_destination(self) -> None:
        root = ET.parse(REPO / "examples" / "single_room.xml").getroot()
        surface = next(root.iter(q("Surface")))
        surface.attrib["constructionIdRef"] = "missing-construction"
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "invalid.xml"
            destination = Path(directory) / "existing.xml"
            ET.ElementTree(root).write(source, encoding="utf-8", xml_declaration=True)
            destination.write_bytes(b"KEEP ORIGINAL")
            with self.assertRaises(ValueError):
                fixer.convert(source, destination, force=True)
            self.assertEqual(destination.read_bytes(), b"KEEP ORIGINAL")

    def test_moves_building_surfaces_to_campus_without_losing_references(self) -> None:
        source_example = ET.parse(REPO / "examples" / "single_room.xml")
        root = source_example.getroot()
        campus = root.find(q("Campus"))
        self.assertIsNotNone(campus)
        assert campus is not None
        building = campus.find(q("Building"))
        self.assertIsNotNone(building)
        assert building is not None
        surfaces = [item for item in list(campus) if item.tag == q("Surface")]
        self.assertEqual(len(surfaces), 6)
        for surface in surfaces:
            campus.remove(surface)
            building.append(surface)

        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "building-surfaces.xml"
            destination = Path(directory) / "campus-surfaces.xml"
            ET.ElementTree(root).write(source, encoding="utf-8", xml_declaration=True)
            fixer.convert(source, destination)
            fixed = ET.parse(destination).getroot()
            fixed_campus = fixed.find(q("Campus"))
            fixed_building = fixed_campus.find(q("Building")) if fixed_campus is not None else None
            self.assertIsNotNone(fixed_campus)
            self.assertIsNotNone(fixed_building)
            assert fixed_campus is not None and fixed_building is not None
            self.assertEqual(sum(item.tag == q("Surface") for item in list(fixed_campus)), 6)
            self.assertFalse(any(item.tag == q("Surface") for item in list(fixed_building)))
            ids = {item.attrib["id"] for item in fixed.iter() if "id" in item.attrib}
            for element in fixed.iter():
                for key, target in element.attrib.items():
                    if key.lower().endswith("idref"):
                        self.assertIn(target, ids, f"unresolved {key}={target}")


if __name__ == "__main__":
    unittest.main()
