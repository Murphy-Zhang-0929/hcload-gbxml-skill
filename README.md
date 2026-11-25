# hcload-gbxml-skill

将建筑参数 JSON 生成鸿业暖通空调负荷计算软件可导入测试的 **gbXML 0.37**。仓库同时是 Hermes Agent skill 和可独立运行的 Python 工具。

核心入口：`SKILL.md`  
生成脚本：`scripts/build_hcload_gbxml.py`  
参数示例：`examples/single_room.json`

## 功能

- 写入地点、建筑、楼层、空调分区和矩形房间。
- 写入房间面积、体积、人员、照明、设备功率和 24 小时作息。
- 写入南向/东向/北向/西向外墙、屋面、地面及外窗 Opening。
- 写入 Construction、Layer、Material、K 值、厚度、导热系数、密度和比热。
- 将 `Surface` 输出为 `Campus` 的直接子节点，适配本机鸿业实测的导入要求。
- 校验 ID 引用、矩形几何、外窗边界和作息长度；输出已存在时默认拒绝覆盖。
- 仅依赖 Python 标准库，支持 Linux、macOS 和 Windows 文件生成。

## 快速开始

要求 Python 3.10+：

```bash
git clone https://github.com/Murphy-Zhang-0929/hcload-gbxml-skill.git
cd hcload-gbxml-skill
python scripts/build_hcload_gbxml.py examples/single_room.json output/single_room.xml
```

成功输出类似：

```text
Summary: rooms=1, surfaces=6, openings=1, constructions=3, materials=11, references=...
Structural/internal-reference checks: PASS
```

把 `output/single_room.xml` 在鸿业 HCLoad 中打开，另存为新的 `.hclx` 工程，再核对详细负荷。**不要直接覆盖已有工程。**

修改参数时复制示例 JSON，不要直接改 Python：

```bash
cp examples/single_room.json my_building.json
python scripts/build_hcload_gbxml.py my_building.json output/my_building.xml
```

Windows 可用 `copy` 代替 `cp`，或直接在编辑器中另存 JSON。

## JSON 参数结构

| 字段 | 含义 |
|---|---|
| `location` | 地点名称、纬度、经度 |
| `building.storeys` | 楼层 ID、名称、标高 |
| `rooms[].origin` | 房间左前下角 `[x, y, z]`，单位 m |
| `rooms[].width/depth/height` | 房间 X 向宽度、Y 向进深、高度，单位 m |
| `rooms[].exterior_walls` | south/east/north/west 分别引用的外墙构造 |
| `rooms[].roof/floor` | 可选屋面、地面构造引用 |
| `rooms[].openings` | 外窗所属墙、宽度、高度、沿墙偏移、窗台高和 WindowType |
| `constructions[]` | 构造名称、K 值 `u_value` 和 Layer 引用 |
| `layers[]` | 有序材料 ID 列表 |
| `materials[]` | 厚度 m、导热系数 W/(m·K)、密度 kg/m³、比热 J/(kg·K) |
| `window_types[]` | 外窗 K 值、SHGC、可见光透射比 |
| `schedules[]` | 24 个 0～1 的小时作息值 |

详细字段可直接对照 `examples/single_room.json`。ID 使用英文字母、数字、点、下划线或连字符，并以字母/下划线开头。

### 多房间边界

脚本支持写多个矩形房间，但每个房间的 `exterior_walls` 都表示外露墙。它**不会自动识别共享墙、生成内墙或推断相邻房间**；多房间实际工程必须先明确这些拓扑关系，并逐房间验收。

## 修复已有 gbXML

如果已有文件把 Surface 放在 Building 下，可另存修复：

```bash
python scripts/fix_gbxml_for_hcload.py input.xml output/repaired.xml
```

该脚本只移动 Building 的直接 Surface 子节点，不修改构造或材料；输入与输出必须是不同文件。已有输出默认拒绝覆盖，确认可替换时才使用 `--force`。两个脚本都先写唯一临时文件、校验后原子替换，转换失败不会删除已有输出。

## 鸿业兼容性与限制

本机实测环境为安装目录 HCLoad 10.0、EXE 文件/产品版本 6.0.0.0：

| 项目 | 实测结论 |
|---|---|
| 建筑、楼层、房间 | 可导入 |
| 外墙尺寸、构造、材料分层、K 值 | 可导入，重算及保存重开后保留 |
| 屋面尺寸、构造、材料分层、K 值 | 可导入，重算及保存重开后保留 |
| 外窗 | 初次曾导入几何，但自定义 WindowType 未保留，重算后子对象消失 |
| 地面 | 可触发生成默认楼板，但自定义地面构造/K 值未通过验收 |

因此本仓库提供的是**生成和验证工作流**，不是鸿业官方 SDK，也不承诺所有版本或所有围护结构对象均能导入。完整记录见 `references/hcload-compatibility.md`。

示例中的地点、构造、K 值、人员、照明和设备均为测试值，不能直接用于实际住宅工程。

## 作为 Hermes Skill 使用

将整个目录放到当前 Hermes profile 的 `skills/hvac/hcload-gbxml/` 下，然后开启新会话，让技能加载器重新扫描。也可以在支持 `SKILL.md` 的其他 agent 中把本目录作为技能包使用。

## 测试

```bash
python -m unittest discover -s tests -v
```

测试不需要鸿业或网络，覆盖参数生成、Campus 层级、几何、K 值、引用完整性、外窗越界、重复 ID、作息长度、确定性输出和覆盖保护。

## 仓库结构

```text
SKILL.md
scripts/
  build_hcload_gbxml.py
  fix_gbxml_for_hcload.py
examples/
  single_room.json
references/
  hcload-compatibility.md
tests/
  test_build_hcload_gbxml.py
```

## License

MIT，见 `LICENSE`。
