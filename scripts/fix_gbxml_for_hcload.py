#!/usr/bin/env python3
"""将测试 gbXML 的 Surface 从 Building 移到 Campus，适配本机鸿业导入。

仅处理 Building 的直接 Surface 子节点；不修改几何、构造、材料或室内参数。
这是针对 HCLoad 10.0（EXE 6.0.0.0）实测得到的兼容转换，不是官方 SDK。
"""
from __future__ import annotations

import argparse
from pathlib import Path
import tempfile
import xml.etree.ElementTree as ET

NS = "http://www.gbxml.org/schema"
ET.register_namespace("", NS)


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def direct_children(element: ET.Element, name: str) -> list[ET.Element]:
    return [child for child in list(element) if local(child.tag) == name]


def descendants(element: ET.Element, name: str) -> list[ET.Element]:
    return [item for item in element.iter() if local(item.tag) == name]


def convert(source: Path, destination: Path, *, force: bool = False) -> None:
    if source.resolve() == destination.resolve():
        raise ValueError("destination 必须与 source 不同，避免覆盖原文件")
    if destination.exists() and not force:
        raise FileExistsError(f"输出已存在：{destination}；确认可替换后才使用 --force")
    tree = ET.parse(source)
    root = tree.getroot()
    campuses = descendants(root, "Campus")
    if len(campuses) != 1:
        raise ValueError(f"要求恰好 1 个 Campus，实际为 {len(campuses)}")
    campus = campuses[0]

    moved = 0
    for building in direct_children(campus, "Building"):
        surfaces = direct_children(building, "Surface")
        insert_at = list(campus).index(building) + 1
        for surface in surfaces:
            building.remove(surface)
            campus.insert(insert_at, surface)
            insert_at += 1
            moved += 1

    existing = len(direct_children(campus, "Surface"))
    if moved == 0 and existing == 0:
        raise ValueError("Building 下没有可移动的 Surface，Campus 下也没有 Surface")

    ET.indent(tree, space="  ")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        prefix=destination.name + ".", suffix=".tmp", dir=destination.parent, delete=False
    ) as handle:
        temporary = Path(handle.name)
    try:
        tree.write(temporary, encoding="utf-8", xml_declaration=True)

        # 重新读取临时输出并校验，失败时只删除临时文件，不碰已有目标文件。
        check = ET.parse(temporary).getroot()
        check_campus = descendants(check, "Campus")[0]
        surfaces = direct_children(check_campus, "Surface")
        construction_ids = {
            item.attrib["id"] for item in descendants(check, "Construction") if "id" in item.attrib
        }
        space_ids = {
            item.attrib["id"] for item in descendants(check, "Space") if "id" in item.attrib
        }
        errors: list[str] = []
        for surface in surfaces:
            sid = surface.attrib.get("id", "<无id>")
            construction_ref = surface.attrib.get("constructionIdRef")
            if construction_ref and construction_ref not in construction_ids:
                errors.append(f"{sid}: 未找到 Construction {construction_ref}")
            for adjacent in direct_children(surface, "AdjacentSpaceId"):
                space_ref = adjacent.attrib.get("spaceIdRef")
                if space_ref and space_ref not in space_ids:
                    errors.append(f"{sid}: 未找到 Space {space_ref}")
            geometry = next(iter(direct_children(surface, "RectangularGeometry")), None)
            if geometry is not None:
                values = {}
                for name in ("Width", "Height"):
                    node = next(iter(direct_children(geometry, name)), None)
                    values[name] = float(node.text) if node is not None and node.text else 0.0
                if values["Width"] <= 0 or values["Height"] <= 0:
                    errors.append(f"{sid}: RectangularGeometry 宽/高无效 {values}")
        if errors:
            raise ValueError("；".join(errors))
        temporary.replace(destination)
    finally:
        temporary.unlink(missing_ok=True)

    print(f"输出: {destination}")
    print(f"本次移动 Surface: {moved}；Campus 直接 Surface 总数: {len(surfaces)}")
    print(f"外墙: {sum(s.attrib.get('surfaceType') == 'ExteriorWall' for s in surfaces)}；"
          f"屋面: {sum(s.attrib.get('surfaceType') == 'Roof' for s in surfaces)}；"
          f"外窗/门洞: {sum(len(direct_children(s, 'Opening')) for s in surfaces)}")
    print("内部引用及矩形几何检查: PASS")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="输入 gbXML，不覆盖该文件")
    parser.add_argument("destination", type=Path, help="输出 gbXML")
    parser.add_argument("--force", action="store_true", help="确认替换已存在的输出文件")
    args = parser.parse_args()
    if args.source.resolve() == args.destination.resolve():
        parser.error("destination 必须与 source 不同，避免覆盖原文件")
    convert(args.source, args.destination, force=args.force)


if __name__ == "__main__":
    main()
