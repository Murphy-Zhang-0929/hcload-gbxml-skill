#!/usr/bin/env python3
"""Generate HCLoad-oriented gbXML 0.37 from a JSON building-parameter file.

The generator uses only the Python standard library. It performs structural and
internal-reference checks, not official gbXML XSD validation or HCLoad import
verification. See SKILL.md and references/hcload-compatibility.md for limits.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import re
import sys
import tempfile
import xml.etree.ElementTree as ET
from typing import Any, Iterable, Sequence

NS = "http://www.gbxml.org/schema"
VERSION = "0.1.0"
ID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]*$")
WALLS = ("south", "east", "north", "west")
WALL_LABELS = {"south": "南外墙", "east": "东外墙", "north": "北外墙", "west": "西外墙"}
WALL_AZIMUTH = {"south": 180.0, "east": 90.0, "north": 0.0, "west": 270.0}


class ModelError(ValueError):
    """Raised when input parameters or generated XML are inconsistent."""


def q(tag: str) -> str:
    return f"{{{NS}}}{tag}"


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def fmt(value: Any) -> str:
    return f"{float(value):.6f}"


def add(parent: ET.Element, tag: str, text: Any | None = None, **attrs: Any) -> ET.Element:
    clean = {key.rstrip("_"): str(value) for key, value in attrs.items() if value is not None}
    node = ET.SubElement(parent, q(tag), clean)
    if text is not None:
        node.text = str(text)
    return node


def mapping(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ModelError(f"{path} must be an object")
    return value


def array(value: Any, path: str) -> list[Any]:
    if not isinstance(value, list):
        raise ModelError(f"{path} must be an array")
    return value


def required_text(container: dict[str, Any], key: str, path: str) -> str:
    value = container.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ModelError(f"{path}.{key} must be a non-empty string")
    return value.strip()


def required_id(container: dict[str, Any], key: str, path: str) -> str:
    value = required_text(container, key, path)
    if not ID_RE.fullmatch(value):
        raise ModelError(f"{path}.{key} must match {ID_RE.pattern}; got {value!r}")
    return value


def number(
    value: Any,
    path: str,
    *,
    positive: bool = False,
    nonnegative: bool = False,
) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ModelError(f"{path} must be a number")
    result = float(value)
    if not math.isfinite(result):
        raise ModelError(f"{path} must be finite")
    if positive and result <= 0:
        raise ModelError(f"{path} must be > 0")
    if nonnegative and result < 0:
        raise ModelError(f"{path} must be >= 0")
    return result


def optional_number(
    container: dict[str, Any],
    key: str,
    path: str,
    *,
    positive: bool = False,
    nonnegative: bool = False,
) -> float | None:
    if key not in container or container[key] is None:
        return None
    return number(container[key], f"{path}.{key}", positive=positive, nonnegative=nonnegative)


def origin_of(room: dict[str, Any], path: str) -> tuple[float, float, float]:
    origin = array(room.get("origin"), f"{path}.origin")
    if len(origin) != 3:
        raise ModelError(f"{path}.origin must contain exactly [x, y, z]")
    return tuple(number(value, f"{path}.origin[{index}]") for index, value in enumerate(origin))  # type: ignore[return-value]


def indexed_ids(items: Iterable[Any], path: str) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for index, raw in enumerate(items):
        item = mapping(raw, f"{path}[{index}]")
        item_path = f"{path}[{index}]"
        item_id = required_id(item, "id", item_path)
        if item_id in result:
            raise ModelError(f"duplicate id {item_id!r} in {path}")
        result[item_id] = item
    return result


def validate_model(data: Any) -> dict[str, Any]:
    root = mapping(data, "root")
    if root.get("schema_version") != 1:
        raise ModelError("root.schema_version must be 1")

    location = mapping(root.get("location"), "root.location")
    required_text(location, "name", "root.location")
    latitude = number(location.get("latitude"), "root.location.latitude")
    longitude = number(location.get("longitude"), "root.location.longitude")
    if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
        raise ModelError("location latitude/longitude is outside its valid range")

    building = mapping(root.get("building"), "root.building")
    required_id(building, "id", "root.building")
    required_text(building, "name", "root.building")
    storeys = array(building.get("storeys"), "root.building.storeys")
    if not storeys:
        raise ModelError("root.building.storeys must not be empty")
    storey_map = indexed_ids(storeys, "root.building.storeys")
    for storey_id, storey in storey_map.items():
        required_text(storey, "name", f"storey {storey_id}")
        number(storey.get("level"), f"storey {storey_id}.level")

    zones = indexed_ids(array(root.get("zones"), "root.zones"), "root.zones")
    constructions = indexed_ids(array(root.get("constructions"), "root.constructions"), "root.constructions")
    layers = indexed_ids(array(root.get("layers"), "root.layers"), "root.layers")
    materials = indexed_ids(array(root.get("materials"), "root.materials"), "root.materials")
    window_types = indexed_ids(array(root.get("window_types", []), "root.window_types"), "root.window_types")
    schedules = indexed_ids(array(root.get("schedules", []), "root.schedules"), "root.schedules")

    for construction_id, construction in constructions.items():
        path = f"construction {construction_id}"
        required_text(construction, "name", path)
        optional_number(construction, "u_value", path, positive=True)
        layer_id = required_id(construction, "layer_id", path)
        if layer_id not in layers:
            raise ModelError(f"{path}.layer_id references unknown layer {layer_id!r}")

    for layer_id, layer in layers.items():
        path = f"layer {layer_id}"
        material_ids = array(layer.get("material_ids"), path + ".material_ids")
        if not material_ids:
            raise ModelError(f"{path}.material_ids must not be empty")
        for index, material_id in enumerate(material_ids):
            if not isinstance(material_id, str) or material_id not in materials:
                raise ModelError(f"{path}.material_ids[{index}] references an unknown material")

    for material_id, material in materials.items():
        path = f"material {material_id}"
        required_text(material, "name", path)
        for key in ("thickness", "conductivity", "density", "specific_heat"):
            number(material.get(key), f"{path}.{key}", positive=True)

    for window_id, window in window_types.items():
        path = f"window_type {window_id}"
        required_text(window, "name", path)
        optional_number(window, "u_value", path, positive=True)
        for key in ("shgc", "visible_transmittance"):
            value = optional_number(window, key, path, nonnegative=True)
            if value is not None and value > 1:
                raise ModelError(f"{path}.{key} must be <= 1")

    for schedule_id, schedule in schedules.items():
        path = f"schedule {schedule_id}"
        required_text(schedule, "name", path)
        values = array(schedule.get("values"), path + ".values")
        if len(values) != 24:
            raise ModelError(f"{path}.values must contain exactly 24 hourly fractions")
        for index, value in enumerate(values):
            fraction = number(value, f"{path}.values[{index}]", nonnegative=True)
            if fraction > 1:
                raise ModelError(f"{path}.values[{index}] must be <= 1")

    rooms = array(root.get("rooms"), "root.rooms")
    if not rooms:
        raise ModelError("root.rooms must not be empty")
    room_map = indexed_ids(rooms, "root.rooms")
    opening_ids: set[str] = set()
    for room_id, room in room_map.items():
        path = f"room {room_id}"
        required_text(room, "name", path)
        storey_id = required_id(room, "storey_id", path)
        if storey_id not in storey_map:
            raise ModelError(f"{path}.storey_id references unknown storey {storey_id!r}")
        zone_id = room.get("zone_id")
        if zone_id is not None and zone_id not in zones:
            raise ModelError(f"{path}.zone_id references unknown zone {zone_id!r}")
        origin_of(room, path)
        width = number(room.get("width"), f"{path}.width", positive=True)
        depth = number(room.get("depth"), f"{path}.depth", positive=True)
        height = number(room.get("height"), f"{path}.height", positive=True)
        for key in ("lighting_power_density", "equipment_power_density"):
            optional_number(room, key, path, nonnegative=True)
        for key in ("people_schedule", "light_schedule", "equipment_schedule"):
            schedule_id = room.get(key)
            if schedule_id is not None and schedule_id not in schedules:
                raise ModelError(f"{path}.{key} references unknown schedule {schedule_id!r}")
        people = room.get("people")
        if people is not None:
            people = mapping(people, f"{path}.people")
            number(people.get("count"), f"{path}.people.count", nonnegative=True)
            for key in ("total_gain", "sensible_gain", "latent_gain"):
                optional_number(people, key, f"{path}.people", nonnegative=True)

        walls = mapping(room.get("exterior_walls"), f"{path}.exterior_walls")
        if not walls:
            raise ModelError(f"{path}.exterior_walls must contain at least one exposed wall")
        unknown_walls = set(walls) - set(WALLS)
        if unknown_walls:
            raise ModelError(f"{path}.exterior_walls has unknown sides: {sorted(unknown_walls)}")
        for side, construction_id in walls.items():
            if construction_id not in constructions:
                raise ModelError(f"{path}.exterior_walls.{side} references unknown construction {construction_id!r}")
        for kind in ("roof", "floor"):
            construction_id = room.get(kind)
            if construction_id is not None and construction_id not in constructions:
                raise ModelError(f"{path}.{kind} references unknown construction {construction_id!r}")

        for index, raw_opening in enumerate(array(room.get("openings", []), f"{path}.openings")):
            opening_path = f"{path}.openings[{index}]"
            opening = mapping(raw_opening, opening_path)
            opening_id = required_id(opening, "id", opening_path)
            if opening_id in opening_ids:
                raise ModelError(f"duplicate opening id {opening_id!r}")
            opening_ids.add(opening_id)
            required_text(opening, "name", opening_path)
            side = opening.get("wall")
            if side not in walls:
                raise ModelError(f"{opening_path}.wall must name an exposed wall in this room")
            opening_type = opening.get("type", "OperableWindow")
            if opening_type not in {"OperableWindow", "FixedWindow"}:
                raise ModelError(f"{opening_path}.type must be OperableWindow or FixedWindow")
            window_type = required_id(opening, "window_type", opening_path)
            if window_type not in window_types:
                raise ModelError(f"{opening_path}.window_type references unknown WindowType {window_type!r}")
            opening_width = number(opening.get("width"), f"{opening_path}.width", positive=True)
            opening_height = number(opening.get("height"), f"{opening_path}.height", positive=True)
            offset = number(opening.get("offset", 0), f"{opening_path}.offset", nonnegative=True)
            sill = number(opening.get("sill_height", 0), f"{opening_path}.sill_height", nonnegative=True)
            wall_length = width if side in {"south", "north"} else depth
            if offset + opening_width > wall_length + 1e-9:
                raise ModelError(f"{opening_path} extends beyond the {side} wall length")
            if sill + opening_height > height + 1e-9:
                raise ModelError(f"{opening_path} extends beyond the room height")

    year = root.get("schedule_year", 2026)
    if isinstance(year, bool) or not isinstance(year, int) or not 2000 <= year <= 9999:
        raise ModelError("root.schedule_year must be an integer from 2000 through 9999")
    return root


def point(parent: ET.Element, xyz: Sequence[float]) -> None:
    node = add(parent, "CartesianPoint")
    for value in xyz:
        add(node, "Coordinate", fmt(value))


def polyloop(parent: ET.Element, points: Iterable[Sequence[float]]) -> ET.Element:
    loop = add(parent, "PolyLoop")
    for xyz in points:
        point(loop, xyz)
    return loop


def planar(parent: ET.Element, points: Iterable[Sequence[float]]) -> ET.Element:
    geometry = add(parent, "PlanarGeometry")
    polyloop(geometry, points)
    return geometry


def rectangle(
    parent: ET.Element,
    origin: Sequence[float],
    azimuth: float,
    tilt: float,
    width: float,
    height: float,
) -> None:
    geometry = add(parent, "RectangularGeometry")
    add(geometry, "Azimuth", fmt(azimuth))
    point(geometry, origin)
    add(geometry, "Tilt", fmt(tilt))
    add(geometry, "Height", fmt(height))
    add(geometry, "Width", fmt(width))


def room_geometry(room: dict[str, Any]) -> dict[str, Any]:
    x, y, z = room["origin"]
    width, depth, height = float(room["width"]), float(room["depth"]), float(room["height"])
    top = z + height
    plan = [(x, y, z), (x + width, y, z), (x + width, y + depth, z), (x, y + depth, z)]
    # Outward normals for the closed room shell: roof +Z, floor -Z.
    roof = [(x, y, top), (x + width, y, top), (x + width, y + depth, top), (x, y + depth, top)]
    floor = [(x, y, z), (x, y + depth, z), (x + width, y + depth, z), (x + width, y, z)]
    walls = {
        "south": [(x, y, z), (x + width, y, z), (x + width, y, top), (x, y, top)],
        "east": [(x + width, y, z), (x + width, y + depth, z), (x + width, y + depth, top), (x + width, y, top)],
        "north": [(x + width, y + depth, z), (x, y + depth, z), (x, y + depth, top), (x + width, y + depth, top)],
        "west": [(x, y + depth, z), (x, y, z), (x, y, top), (x, y + depth, top)],
    }
    return {"x": x, "y": y, "z": z, "top": top, "width": width, "depth": depth, "height": height, "plan": plan, "floor": floor, "roof": roof, "walls": walls}


def surface_specs(room: dict[str, Any]) -> list[dict[str, Any]]:
    geometry = room_geometry(room)
    room_id = room["id"]
    specs: list[dict[str, Any]] = []
    for side in WALLS:
        construction_id = room["exterior_walls"].get(side)
        if construction_id is None:
            continue
        specs.append({
            "id": f"{room_id}-wall-{side}",
            "name": f"{room['name']} {WALL_LABELS[side]}",
            "type": "ExteriorWall",
            "construction": construction_id,
            "points": geometry["walls"][side],
            "origin": geometry["walls"][side][0],
            "azimuth": WALL_AZIMUTH[side],
            "tilt": 90.0,
            "width": geometry["width"] if side in {"south", "north"} else geometry["depth"],
            "height": geometry["height"],
            "wall": side,
        })
    if room.get("roof"):
        specs.append({
            "id": f"{room_id}-roof", "name": f"{room['name']} 屋面", "type": "Roof",
            "construction": room["roof"], "points": geometry["roof"], "origin": geometry["roof"][0],
            "azimuth": 0.0, "tilt": 0.0, "width": geometry["width"], "height": geometry["depth"], "wall": None,
        })
    if room.get("floor"):
        specs.append({
            "id": f"{room_id}-floor", "name": f"{room['name']} 地面", "type": "SlabOnGrade",
            "construction": room["floor"], "points": geometry["floor"], "origin": geometry["floor"][0],
            "azimuth": 0.0, "tilt": 180.0, "width": geometry["width"], "height": geometry["depth"], "wall": None,
        })
    return specs


def opening_points(room: dict[str, Any], opening: dict[str, Any]) -> list[tuple[float, float, float]]:
    geometry = room_geometry(room)
    x, y, z, top = geometry["x"], geometry["y"], geometry["z"], geometry["top"]
    width, depth = geometry["width"], geometry["depth"]
    offset, sill = float(opening.get("offset", 0)), float(opening.get("sill_height", 0))
    opening_width, opening_height = float(opening["width"]), float(opening["height"])
    bottom, upper = z + sill, z + sill + opening_height
    side = opening["wall"]
    if side == "south":
        first, second = (x + offset, y, bottom), (x + offset + opening_width, y, bottom)
    elif side == "east":
        first, second = (x + width, y + offset, bottom), (x + width, y + offset + opening_width, bottom)
    elif side == "north":
        first, second = (x + width - offset, y + depth, bottom), (x + width - offset - opening_width, y + depth, bottom)
    else:
        first, second = (x, y + depth - offset, bottom), (x, y + depth - offset - opening_width, bottom)
    return [first, second, (second[0], second[1], upper), (first[0], first[1], upper)]


def build_xml(data: dict[str, Any]) -> ET.Element:
    ET.register_namespace("", NS)
    root = ET.Element(q("gbXML"), {
        "temperatureUnit": "C", "lengthUnit": "Meters", "areaUnit": "SquareMeters",
        "volumeUnit": "CubicMeters", "useSIUnitsForResults": "true", "version": "0.37",
    })
    building_data = data["building"]
    campus = add(root, "Campus", id="campus-hcload")
    location = add(campus, "Location")
    add(location, "Name", data["location"]["name"])
    add(location, "Latitude", fmt(data["location"]["latitude"]))
    add(location, "Longitude", fmt(data["location"]["longitude"]))

    building = add(campus, "Building", id=building_data["id"], buildingType=building_data.get("type", "Office"))
    add(building, "Name", building_data["name"])
    if building_data.get("description"):
        add(building, "Description", building_data["description"])
    add(building, "Area", fmt(sum(float(room["width"]) * float(room["depth"]) for room in data["rooms"])))

    for storey_data in building_data["storeys"]:
        storey = add(building, "BuildingStorey", id=storey_data["id"])
        add(storey, "Name", storey_data["name"])
        add(storey, "Level", fmt(storey_data["level"]))
        storey_rooms = [room for room in data["rooms"] if room["storey_id"] == storey_data["id"]]
        if storey_rooms:
            geometries = [room_geometry(room) for room in storey_rooms]
            min_x = min(item["x"] for item in geometries)
            min_y = min(item["y"] for item in geometries)
            max_x = max(item["x"] + item["width"] for item in geometries)
            max_y = max(item["y"] + item["depth"] for item in geometries)
            level = float(storey_data["level"])
            planar(storey, [(min_x, min_y, level), (max_x, min_y, level), (max_x, max_y, level), (min_x, max_y, level)])

    all_specs: list[tuple[dict[str, Any], dict[str, Any], dict[str, Any]]] = []
    for room in data["rooms"]:
        geometry = room_geometry(room)
        space = add(building, "Space", id=room["id"], spaceType=room.get("space_type", "OfficeOpenPlan"),
                    zoneIdRef=room.get("zone_id"), conditionType=room.get("condition_type", "HeatedAndCooled"),
                    buildingStoreyIdRef=room["storey_id"], peopleScheduleIdRef=room.get("people_schedule"),
                    lightScheduleIdRef=room.get("light_schedule"), equipmentScheduleIdRef=room.get("equipment_schedule"))
        add(space, "Name", room["name"])
        if room.get("description"):
            add(space, "Description", room["description"])
        people = room.get("people")
        if people:
            add(space, "PeopleNumber", people["count"], unit="NumberOfPeople")
            for key, gain_type in (("total_gain", "Total"), ("sensible_gain", "Sensible"), ("latent_gain", "Latent")):
                if people.get(key) is not None:
                    add(space, "PeopleHeatGain", people[key], unit="WattPerPerson", heatGainType=gain_type)
        if room.get("lighting_power_density") is not None:
            add(space, "LightPowerPerArea", room["lighting_power_density"], unit="WattPerSquareMeter")
        if room.get("equipment_power_density") is not None:
            add(space, "EquipPowerPerArea", room["equipment_power_density"], unit="WattPerSquareMeter")
        add(space, "Area", fmt(geometry["width"] * geometry["depth"]))
        add(space, "Volume", fmt(geometry["width"] * geometry["depth"] * geometry["height"]))
        planar(space, geometry["plan"])
        shell = add(space, "ShellGeometry", id=f"{room['id']}-shell", unit="Meters")
        closed = add(shell, "ClosedShell")
        for side in WALLS:
            polyloop(closed, geometry["walls"][side])
        polyloop(closed, geometry["roof"])
        polyloop(closed, geometry["floor"])
        specs = surface_specs(room)
        for spec in specs:
            boundary = add(space, "SpaceBoundary", surfaceIdRef=spec["id"])
            planar(boundary, spec["points"])
            all_specs.append((room, spec, geometry))

    # HCLoad 10.0 / EXE 6.0.0.0 imported these direct Campus surfaces in the
    # local test. Equivalent surfaces nested under Building were not imported.
    for room, spec, _geometry in all_specs:
        surface = add(campus, "Surface", id=spec["id"], surfaceType=spec["type"], constructionIdRef=spec["construction"])
        add(surface, "Name", spec["name"])
        if spec.get("description"):
            add(surface, "Description", spec["description"])
        add(surface, "AdjacentSpaceId", spaceIdRef=room["id"])
        rectangle(surface, spec["origin"], spec["azimuth"], spec["tilt"], spec["width"], spec["height"])
        planar(surface, spec["points"])
        if spec["wall"] is None:
            continue
        for opening_data in room.get("openings", []):
            if opening_data["wall"] != spec["wall"]:
                continue
            opening = add(surface, "Opening", id=opening_data["id"], openingType=opening_data.get("type", "OperableWindow"),
                          windowTypeIdRef=opening_data["window_type"])
            add(opening, "Name", opening_data["name"])
            if opening_data.get("description"):
                add(opening, "Description", opening_data["description"])
            points = opening_points(room, opening_data)
            rectangle(opening, points[0], spec["azimuth"], 90.0, float(opening_data["width"]), float(opening_data["height"]))
            planar(opening, points)

    for zone_data in data["zones"]:
        zone = add(root, "Zone", id=zone_data["id"])
        add(zone, "Name", zone_data.get("name", zone_data["id"]))
        if zone_data.get("description"):
            add(zone, "Description", zone_data["description"])
    for construction_data in data["constructions"]:
        construction = add(root, "Construction", id=construction_data["id"])
        add(construction, "Name", construction_data["name"])
        if construction_data.get("description"):
            add(construction, "Description", construction_data["description"])
        add(construction, "LayerId", layerIdRef=construction_data["layer_id"])
        if construction_data.get("u_value") is not None:
            add(construction, "U-value", construction_data["u_value"], unit="WPerSquareMeterK")
    for layer_data in data["layers"]:
        layer = add(root, "Layer", id=layer_data["id"])
        if layer_data.get("description"):
            add(layer, "Description", layer_data["description"])
        for material_id in layer_data["material_ids"]:
            add(layer, "MaterialId", materialIdRef=material_id)
    for material_data in data["materials"]:
        material = add(root, "Material", id=material_data["id"])
        add(material, "Name", material_data["name"])
        if material_data.get("description"):
            add(material, "Description", material_data["description"])
        add(material, "Thickness", material_data["thickness"], unit="Meters")
        add(material, "Conductivity", material_data["conductivity"], unit="WPerMeterK")
        add(material, "Density", material_data["density"], unit="KgPerCubicM")
        add(material, "SpecificHeat", material_data["specific_heat"], unit="JPerKgK")
    for window_data in data.get("window_types", []):
        window = add(root, "WindowType", id=window_data["id"])
        add(window, "Name", window_data["name"])
        if window_data.get("description"):
            add(window, "Description", window_data["description"])
        if window_data.get("u_value") is not None:
            add(window, "U-value", window_data["u_value"], unit="WPerSquareMeterK")
        if window_data.get("shgc") is not None:
            add(window, "SolarHeatGainCoeff", window_data["shgc"], unit="Fraction")
        if window_data.get("visible_transmittance") is not None:
            add(window, "Transmittance", window_data["visible_transmittance"], unit="Fraction", type="Visible")

    year = data.get("schedule_year", 2026)
    for schedule_data in data.get("schedules", []):
        schedule_id = schedule_data["id"]
        schedule = add(root, "Schedule", id=schedule_id, type="Fraction")
        add(schedule, "Name", schedule_data["name"])
        year_schedule = add(schedule, "YearSchedule", id=f"{schedule_id}-year")
        add(year_schedule, "BeginDate", f"{year:04d}-01-01")
        add(year_schedule, "EndDate", f"{year:04d}-12-31")
        add(year_schedule, "WeekScheduleId", weekScheduleIdRef=f"{schedule_id}-week")
        week = add(root, "WeekSchedule", id=f"{schedule_id}-week", type="Fraction")
        add(week, "Day", dayType="All", dayScheduleIdRef=f"{schedule_id}-day")
        day = add(root, "DaySchedule", id=f"{schedule_id}-day", type="Fraction")
        for value in schedule_data["values"]:
            add(day, "ScheduleValue", fmt(value))

    history = add(root, "DocumentHistory")
    program = add(history, "ProgramInfo", id="hcload-gbxml-skill")
    add(program, "CompanyName", "Murphy-Zhang-0929")
    add(program, "ProductName", "HCLoad-oriented gbXML parameter generator")
    add(program, "Version", VERSION)
    add(program, "Platform", "Cross-platform Python")
    return root


def validate_xml(root: ET.Element) -> dict[str, int]:
    if local(root.tag) != "gbXML" or root.attrib.get("version") != "0.37":
        raise ModelError("generated root is not gbXML 0.37")
    ids: set[str] = set()
    unresolved: list[str] = []
    references: list[tuple[str, str]] = []
    for element in root.iter():
        element_id = element.attrib.get("id")
        if element_id:
            if element_id in ids:
                raise ModelError(f"duplicate XML id {element_id!r}")
            ids.add(element_id)
        for key, value in element.attrib.items():
            if key.lower().endswith("idref"):
                references.append((f"{local(element.tag)}.{key}", value))
    for label, target in references:
        if target not in ids:
            unresolved.append(f"{label} -> {target}")
    if unresolved:
        raise ModelError("unresolved XML references: " + "; ".join(unresolved))

    campuses = [item for item in root.iter() if local(item.tag) == "Campus"]
    if len(campuses) != 1:
        raise ModelError("generated XML must contain exactly one Campus")
    surfaces = [item for item in list(campuses[0]) if local(item.tag) == "Surface"]
    if not surfaces:
        raise ModelError("generated XML has no direct Campus surfaces")
    for building in [item for item in root.iter() if local(item.tag) == "Building"]:
        if any(local(child.tag) == "Surface" for child in list(building)):
            raise ModelError("Surface must not be nested under Building for the HCLoad-compatible layout")
    for element in root.iter():
        if local(element.tag) == "RectangularGeometry":
            values = {}
            for name in ("Width", "Height"):
                child = next((item for item in list(element) if local(item.tag) == name), None)
                values[name] = float(child.text) if child is not None and child.text else 0.0
            if values["Width"] <= 0 or values["Height"] <= 0:
                raise ModelError(f"invalid rectangular geometry on {element.getparent() if hasattr(element, 'getparent') else 'element'}")
    return {
        "rooms": sum(local(item.tag) == "Space" for item in root.iter()),
        "surfaces": len(surfaces),
        "openings": sum(local(item.tag) == "Opening" for item in root.iter()),
        "constructions": sum(local(item.tag) == "Construction" for item in root.iter()),
        "materials": sum(local(item.tag) == "Material" for item in root.iter()),
        "references": len(references),
    }


def generate(source: Path, destination: Path, *, force: bool = False) -> dict[str, int]:
    if source.resolve() == destination.resolve():
        raise ModelError("input JSON and output XML must be different files")
    if destination.exists() and not force:
        raise FileExistsError(f"output exists: {destination}; use --force to replace it")
    with source.open("r", encoding="utf-8-sig") as handle:
        data = validate_model(json.load(handle))
    root = build_xml(data)
    stats = validate_xml(root)
    ET.indent(root, space="  ")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        prefix=destination.name + ".", suffix=".tmp", dir=destination.parent, delete=False
    ) as handle:
        temporary = Path(handle.name)
    try:
        ET.ElementTree(root).write(temporary, encoding="utf-8", xml_declaration=True)
        reparsed = ET.parse(temporary).getroot()
        validate_xml(reparsed)
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)
    return stats


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="building-parameter JSON")
    parser.add_argument("destination", type=Path, help="output gbXML file")
    parser.add_argument("--force", action="store_true", help="replace an existing output file")
    args = parser.parse_args(argv)
    try:
        stats = generate(args.source, args.destination, force=args.force)
    except (OSError, json.JSONDecodeError, ModelError) as exc:
        parser.exit(2, f"error: {exc}\n")
    print(f"Wrote: {args.destination}")
    print("Summary: " + ", ".join(f"{key}={value}" for key, value in stats.items()))
    print("Structural/internal-reference checks: PASS")
    print("HCLoad UI import and native-project verification are still required for engineering use.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
