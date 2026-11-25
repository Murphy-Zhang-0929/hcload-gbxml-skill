---
name: hcload-gbxml
description: Generate building-parameter gbXML for HCLoad verification.
version: 0.1.0
author: Murphy-Zhang-0929, Hermes Agent
license: MIT
platforms: [linux, macos, windows]
metadata:
  hermes:
    tags: [hvac, gbxml, hcload, building-parameters]
    related_skills: []
---

# HCLoad gbXML Skill

把建筑、房间、围护结构、材料和作息参数从 JSON 写成 gbXML 0.37，供鸿业暖通空调负荷计算软件导入。生成器只做确定性的文件生成与结构检查；不会把“XML 校验通过”冒充“鸿业导入或负荷计算通过”。

## When to Use

- 用户要求把建筑参数写入 XML/gbXML，交给鸿业负荷计算。
- 用户需要修改房间尺寸、外墙/屋面构造、材料分层、K 值或室内参数后重新生成 XML。
- 用户已有 gbXML，但鸿业只导入建筑、楼层和房间，需要检查 `Surface` 层级。

Don't use for:

- 自动识别 DWG 房间；本技能不解析 CAD。
- 声称已生成实际工程负荷结果；实际计算必须在鸿业中完成并校核。
- 未经验证就承诺外窗或地面自定义热工参数会被鸿业采用。

## Prerequisites

- Python 3.10 或更高版本；只使用标准库。
- 输入 JSON 遵循 `examples/single_room.json` 的结构。
- 如需实际导入验收，另需 Windows 上的鸿业 HCLoad；它不是运行生成脚本的依赖。

## How to Run

在仓库根目录通过 `terminal` 执行：

```bash
python scripts/build_hcload_gbxml.py examples/single_room.json output/single_room.xml
```

输出已存在时，确认可以替换后才加 `--force`：

```bash
python scripts/build_hcload_gbxml.py examples/single_room.json output/single_room.xml --force
```

已有 gbXML 的 `Surface` 若位于 `Building` 下，可用修复脚本另存，不覆盖原文件；目标文件已存在时默认拒绝替换，确认后才加 `--force`：

```bash
python scripts/fix_gbxml_for_hcload.py input.xml output/repaired.xml
```

## Procedure

1. **收集真实参数。** 复制 `examples/single_room.json` 到新文件，填写地点、楼层、房间 origin/宽/深/高、外墙和屋面构造、材料热物性、人员、照明、设备及作息。CAD 中没有的热工参数必须向用户确认，不得猜测；完成标准是 JSON 中没有未说明的占位值。
2. **保持引用闭合。** 每个房间的 `exterior_walls`、`roof`、`floor` 必须引用已定义的 construction；construction → layer → material 的 ID 必须存在。外窗必须落在已定义的外墙上且不越界；完成标准是生成器不报告未知引用或几何错误。
3. **生成文件。** 用 `terminal` 调用 `scripts/build_hcload_gbxml.py`；完成标准是输出包含 `Structural/internal-reference checks: PASS`，并记录 rooms/surfaces/openings/constructions/materials 数量。
4. **检查关键结果。** 用 `search_files` 或 `read_file` 核对输出中的房间面积、体积、构造 `U-value` 和材料厚度；`Surface` 必须是 `Campus` 的直接子节点，不得位于 `Building` 内。完成标准是这些值与输入 JSON 一致。
5. **交付并进行鸿业验收。** 将 XML 交给用户在鸿业中打开，或在用户明确授权后操作鸿业 GUI。另存为新的 `.hclx`，不得覆盖原工程；完成标准是鸿业详细负荷和保存后的原生工程都显示预期对象及参数。
6. **报告证据等级。** 区分“静态 XML 检查通过”“鸿业界面出现对象”“保存重开后保留”“重新计算后仍保留”。没有执行某一步就明确写未验证，不得跳过等级直接宣称全链路成功。

## Quick Reference

```bash
# 生成示例
python scripts/build_hcload_gbxml.py examples/single_room.json output/single_room.xml

# 运行全部离线测试
python -m unittest discover -s tests -v

# 修复已有文件的 Surface 层级
python scripts/fix_gbxml_for_hcload.py input.xml output/repaired.xml
```

## Pitfalls

- **Campus 层级是本机实测的关键兼容点。** 相同 Surface 放在 Building 下时，本机鸿业只建立房间；移到 Campus 后才建立外墙和屋面。这不是官方完整映射规范。
- **外墙和屋面通过，不等于所有围护结构通过。** 本机 HCLoad 10.0（EXE 6.0.0.0）实测外墙/屋面的几何、构造和 K 值可导入并重算；其他版本必须重新验收。
- **外窗仍有限制。** 初次导入曾形成外窗几何，但自定义 WindowType 被替换为默认窗，后续重算还会移除外窗子对象。不得仅凭 XML 中存在 Opening 就报告外窗成功。
- **地面构造需单独回读。** 生成器使用标准 `SlabOnGrade`；本机鸿业曾生成默认楼板而未保留自定义地面 K 值。
- **多房间不是自动建筑建模。** 脚本可写多个独立矩形房间，但不会识别共享墙、自动生成内墙或判断实际相邻关系；这些关系必须由输入或后续建模明确处理。
- **示例参数不是工程设计值。** 北京地点、K=0.46/0.45、人员、照明和设备参数只用于导入测试，实际项目必须校核气象、朝向、相邻空间和采暖条件。
- **静态检查不是 XSD 验证。** 脚本检查 XML 结构、内部引用和基本矩形几何，不声称通过官方 gbXML schema 或鸿业兼容性认证。

详细实测记录见 `references/hcload-compatibility.md`。

## Verification

离线验收：

1. `python -m unittest discover -s tests -v` 全部通过。
2. 示例输出为 1 个 Space、6 个 Campus Surface、1 个 Opening；面积 20 ㎡、体积 60 m³。
3. 修改 JSON 的宽度、构造 K 值或材料厚度后，输出对应字段随之变化，且无失效引用。

鸿业验收：

1. 打开 XML 后，详细负荷中出现预期外墙和屋面，不只出现建筑树。
2. 逐面核对长、宽、高、面积、构造名称和 K 值。
3. 执行冷热负荷计算，再保存并重开 `.hclx`；对象和参数仍存在才记为通过。
4. 外窗、地面分别验收，不能用外墙/屋面的结果替代。
