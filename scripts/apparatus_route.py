#!/usr/bin/env python3
"""Convert supplied apparatus data to an auditable SVG/PNG/PDF diagram.

The script deliberately does not infer apparatus facts from prose. A calling agent
must extract a source-linked JSON model. No network access or third-party code is
used for modelling, layout, or SVG generation.
"""
from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import json
import math
import platform
import re
import sys
import traceback
import unicodedata
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

SCRIPT_VERSION = "2.0.0"
SVG_NS = "http://www.w3.org/2000/svg"
INKSCAPE_NS = "http://www.inkscape.org/namespaces/inkscape"
ET.register_namespace("", SVG_NS)
ET.register_namespace("inkscape", INKSCAPE_NS)
FLOW_STYLE = {
    "material": {"label": "物料流", "color": "#167D8D", "dash": None, "marker": "material"},
    "signal": {"label": "信号流", "color": "#7651A8", "dash": "9 6", "marker": "signal"},
    "sequence": {"label": "先后关系", "color": "#52606D", "dash": "2 6", "marker": "sequence"},
}
COMPONENT_KINDS = {"device", "vessel", "sensor", "optical", "junction", "other"}
DIRECTIONS = {"forward", "reverse", "bidirectional", "none"}


class PipelineError(Exception):
    def __init__(self, code: str, message: str, exit_code: int = 2):
        super().__init__(message)
        self.code = code
        self.exit_code = exit_code


class Issues:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []

    def add(self, severity: str, code: str, message: str, object_id: str | None = None, **extra: Any) -> None:
        row = {"severity": severity, "code": code, "message": message}
        if object_id is not None:
            row["object_id"] = object_id
        row.update(extra)
        self.items.append(row)

    def extend(self, other: Iterable[dict[str, Any]]) -> None:
        self.items.extend(other)

    @property
    def errors(self) -> list[dict[str, Any]]:
        return [x for x in self.items if x["severity"] == "error"]

    @property
    def warnings(self) -> list[dict[str, Any]]:
        return [x for x in self.items if x["severity"] == "warning"]

    @property
    def infos(self) -> list[dict[str, Any]]:
        return [x for x in self.items if x["severity"] == "info"]


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError as exc:
        raise PipelineError("missing_input", f"缺少输入文件：{path}") from exc
    except UnicodeDecodeError as exc:
        raise PipelineError("invalid_encoding", f"不是有效 UTF-8 JSON：{path}") from exc
    except json.JSONDecodeError as exc:
        raise PipelineError("invalid_json", f"JSON 解析失败：{path}，行 {exc.lineno} 列 {exc.colno}：{exc.msg}") from exc


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def as_text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def resolve_source(value: Any, source_defs: dict[str, Any]) -> str:
    if isinstance(value, str) and value in source_defs:
        value = source_defs[value]
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        material = as_text(value.get("material"))
        locator = as_text(value.get("locator"))
        if material and locator:
            return f"{material}#{locator}"
        return material or locator
    return ""


def endpoint(value: Any) -> dict[str, str] | None:
    if isinstance(value, str):
        if "." not in value:
            return None
        component, port = value.rsplit(".", 1)
        if component.strip() and port.strip():
            return {"component": component.strip(), "port": port.strip()}
    elif isinstance(value, dict):
        component = as_text(value.get("component"))
        port = as_text(value.get("port"))
        if component and port:
            return {"component": component, "port": port}
    return None


def endpoint_text(value: dict[str, str]) -> str:
    return f"{value['component']}.{value['port']}"


def normalize_model(raw: Any) -> tuple[dict[str, Any], Issues]:
    issues = Issues()
    if not isinstance(raw, dict):
        raise PipelineError("invalid_model", "装置模型顶层必须是 JSON 对象。")
    source_defs = raw.get("sources", {})
    if isinstance(source_defs, list):
        source_defs = {as_text(x.get("id")): x for x in source_defs if isinstance(x, dict) and as_text(x.get("id"))}
    if not isinstance(source_defs, dict):
        issues.add("error", "invalid_sources", "sources 必须是对象或含 id 的数组。")
        source_defs = {}
    model: dict[str, Any] = {
        "schema_version": "1.0",
        "title": as_text(raw.get("title")) or "实验装置与技术路线图",
        "components": [],
        "connections": [],
        "steps": [],
        "layout": raw.get("layout") if isinstance(raw.get("layout"), dict) else {},
    }
    components_raw = raw.get("components")
    if not isinstance(components_raw, list) or not components_raw:
        issues.add("error", "missing_components", "缺少非空 components 数组。")
        components_raw = []
    component_ids: set[str] = set()
    codes: dict[str, str] = {}
    for index, item in enumerate(components_raw):
        if not isinstance(item, dict):
            issues.add("error", "invalid_component", f"components[{index}] 不是对象。")
            continue
        cid = as_text(item.get("id"))
        name = as_text(item.get("name"))
        if not cid:
            issues.add("error", "missing_component_id", f"components[{index}] 缺少 id。")
            continue
        if cid in component_ids:
            issues.add("error", "duplicate_component_id", f"部件 id 重复：{cid}", cid)
            continue
        component_ids.add(cid)
        code = as_text(item.get("code")) or cid
        if code in codes:
            issues.add("error", "duplicate_code", f"部件编号 {code} 同时用于 {codes[code]} 和 {cid}。", cid)
        codes[code] = cid
        if not name:
            issues.add("error", "missing_component_name", "部件缺少名称。", cid)
        quantity = item.get("quantity")
        if quantity is None:
            issues.add("warning", "missing_quantity", "数量未给出；图中不假定数量。", cid)
        elif isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
            issues.add("error", "invalid_quantity", "数量必须是正整数或 null。", cid)
        kind = as_text(item.get("kind")) or "device"
        if kind not in COMPONENT_KINDS:
            issues.add("error", "invalid_component_kind", f"不支持的部件类型：{kind}", cid)
        source = resolve_source(item.get("source"), source_defs)
        if not source:
            issues.add("warning", "missing_source", "部件缺少来源定位。", cid)
        ports_raw = item.get("ports", [])
        if not isinstance(ports_raw, list):
            issues.add("error", "invalid_ports", "ports 必须是数组。", cid)
            ports_raw = []
        ports: list[dict[str, Any]] = []
        port_ids: set[str] = set()
        for p_index, port_raw in enumerate(ports_raw):
            if not isinstance(port_raw, dict):
                issues.add("error", "invalid_port", f"ports[{p_index}] 不是对象。", cid)
                continue
            pid = as_text(port_raw.get("id"))
            if not pid:
                issues.add("error", "missing_port_id", f"ports[{p_index}] 缺少 id。", cid)
                continue
            if pid in port_ids:
                issues.add("error", "duplicate_port_id", f"部件内端口 id 重复：{pid}", f"{cid}.{pid}")
                continue
            port_ids.add(pid)
            side = as_text(port_raw.get("side")).upper()
            if side and side not in {"N", "E", "S", "W"}:
                issues.add("error", "invalid_port_side", f"端口 side 必须为 N/E/S/W：{side}", f"{cid}.{pid}")
            port_source = resolve_source(port_raw.get("source"), source_defs) or source
            ports.append({
                "id": pid, "label": as_text(port_raw.get("label")) or pid,
                "side": side or None, "side_origin": as_text(port_raw.get("side_origin")) or ("given" if side else "layout_assigned"),
                "source": port_source,
            })
        layout = item.get("layout") if isinstance(item.get("layout"), dict) else {}
        model["components"].append({
            "id": cid, "code": code, "name": name, "quantity": quantity, "kind": kind,
            "source": source, "ports": ports, "layout": copy.deepcopy(layout),
        })
    comp_map = {c["id"]: c for c in model["components"]}

    connections_raw = raw.get("connections")
    if not isinstance(connections_raw, list) or not connections_raw:
        issues.add("error", "missing_connections", "缺少非空 connections 数组；不能推定装置连接。")
        connections_raw = []
    connection_ids: set[str] = set()
    for index, item in enumerate(connections_raw):
        if not isinstance(item, dict):
            issues.add("error", "invalid_connection", f"connections[{index}] 不是对象。")
            continue
        eid = as_text(item.get("id"))
        if not eid:
            issues.add("error", "missing_connection_id", f"connections[{index}] 缺少 id。")
            continue
        if eid in connection_ids:
            issues.add("error", "duplicate_connection_id", f"连接 id 重复：{eid}", eid)
            continue
        connection_ids.add(eid)
        kind = as_text(item.get("kind"))
        if kind not in FLOW_STYLE:
            issues.add("error", "invalid_flow_kind", "连接 kind 必须为 material/signal/sequence。", eid)
        start = endpoint(item.get("from"))
        end = endpoint(item.get("to"))
        if not start or not end:
            issues.add("error", "invalid_endpoint", "from/to 必须为 部件ID.端口ID 或等价对象。", eid)
            start = start or {"component": "", "port": ""}
            end = end or {"component": "", "port": ""}
        for role, ep in (("from", start), ("to", end)):
            comp = comp_map.get(ep["component"])
            if comp is None:
                issues.add("error", "unknown_component", f"{role} 指向未知部件 {ep['component']}。", eid)
            elif ep["port"] not in {p["id"] for p in comp["ports"]}:
                issues.add("error", "unknown_port", f"{role} 指向未声明端口 {endpoint_text(ep)}。", eid)
        direction = as_text(item.get("direction"))
        if direction not in DIRECTIONS:
            issues.add("error", "missing_or_invalid_direction", f"方向必须为 forward/reverse/bidirectional/none：{direction or '缺失'}", eid)
        source = resolve_source(item.get("source"), source_defs)
        if not source:
            issues.add("warning", "missing_source", "连接缺少来源定位。", eid)
        model["connections"].append({
            "id": eid, "kind": kind, "from": start, "to": end, "direction": direction,
            "label": as_text(item.get("label")), "source": source, "topology": [],
        })

    steps_raw = raw.get("steps")
    if not isinstance(steps_raw, list) or not steps_raw:
        issues.add("error", "missing_steps", "缺少非空 steps 数组；不能编造技术路线。")
        steps_raw = []
    step_ids: set[str] = set()
    orders: dict[int, str] = {}
    for index, item in enumerate(steps_raw):
        if not isinstance(item, dict):
            issues.add("error", "invalid_step", f"steps[{index}] 不是对象。")
            continue
        sid = as_text(item.get("id"))
        if not sid:
            issues.add("error", "missing_step_id", f"steps[{index}] 缺少 id。")
            continue
        if sid in step_ids:
            issues.add("error", "duplicate_step_id", f"步骤 id 重复：{sid}", sid)
            continue
        step_ids.add(sid)
        order = item.get("order")
        if isinstance(order, bool) or not isinstance(order, int) or order <= 0:
            issues.add("error", "invalid_step_order", "步骤 order 必须是正整数。", sid)
        elif order in orders:
            issues.add("error", "duplicate_step_order", f"步骤顺序 {order} 同时用于 {orders[order]} 和 {sid}。", sid)
        else:
            orders[order] = sid
        action = as_text(item.get("action"))
        if not action:
            issues.add("error", "missing_step_action", "步骤缺少资料中的动作描述。", sid)
        component_ids = item.get("component_ids", [])
        if not isinstance(component_ids, list):
            issues.add("error", "invalid_step_components", "component_ids 必须是数组。", sid)
            component_ids = []
        component_ids = [as_text(x) for x in component_ids if as_text(x)]
        for cid in component_ids:
            if cid not in comp_map:
                issues.add("error", "unknown_step_component", f"步骤关联未知部件 {cid}。", sid)
        depends = item.get("depends_on", [])
        if not isinstance(depends, list):
            issues.add("error", "invalid_dependencies", "depends_on 必须是数组。", sid)
            depends = []
        depends = [as_text(x) for x in depends if as_text(x)]
        source = resolve_source(item.get("source"), source_defs)
        if not source:
            issues.add("warning", "missing_source", "步骤缺少来源定位。", sid)
        model["steps"].append({
            "id": sid, "order": order, "action": action, "component_ids": component_ids,
            "depends_on": depends, "source": source,
        })
    step_map = {s["id"]: s for s in model["steps"]}
    for step in model["steps"]:
        for dep in step["depends_on"]:
            if dep not in step_map:
                issues.add("error", "unknown_step_dependency", f"步骤依赖未知步骤 {dep}。", step["id"])
            elif isinstance(step["order"], int) and isinstance(step_map[dep]["order"], int) and step_map[dep]["order"] >= step["order"]:
                issues.add("error", "dependency_order_conflict", f"前置 {dep} 的序号必须早于 {step['id']}，请对照来源 {step['source']}。", step["id"])
        if len(set(step["depends_on"])) != len(step["depends_on"]):
            issues.add("error", "duplicate_dependency", "重复前置关系会产生重叠箭头。", step["id"])
    state: dict[str, int] = {}

    def visit_step(sid: str, trail: list[str]) -> None:
        if state.get(sid) == 1:
            issues.add("error", "step_cycle", "步骤先后关系存在循环：" + " → ".join(trail + [sid]), sid)
            return
        if state.get(sid) == 2 or sid not in step_map:
            return
        state[sid] = 1
        for dep in step_map[sid]["depends_on"]:
            visit_step(dep, trail + [sid])
        state[sid] = 2

    for sid in step_map:
        visit_step(sid, [])

    check_direction_conflicts(model["connections"], issues)
    classify_topology(model, issues)
    connected_ports: dict[str, list[str]] = defaultdict(list)
    associated_components: set[str] = set()
    for edge in model["connections"]:
        connected_ports[endpoint_text(edge["from"])].append(edge["id"])
        connected_ports[endpoint_text(edge["to"])].append(edge["id"])
        associated_components.add(edge["from"]["component"])
        associated_components.add(edge["to"]["component"])
    for step in model["steps"]:
        associated_components.update(step["component_ids"])
    for comp in model["components"]:
        for port in comp["ports"]:
            port["connections"] = connected_ports.get(f"{comp['id']}.{port['id']}", [])
            if not port["connections"]:
                issues.add("warning", "dangling_port", f"声明端口未连接：{comp['id']}.{port['id']}；未自动补线。", f"{comp['id']}.{port['id']}")
        if comp["id"] not in associated_components:
            issues.add("warning", "unassociated_component", "部件未关联任何连接或步骤，可能存在漏项。", comp["id"])
    return model, issues


def actual_orientation(edge: dict[str, Any]) -> tuple[str, str, str]:
    start, end = endpoint_text(edge["from"]), endpoint_text(edge["to"])
    direction = edge["direction"]
    if direction == "reverse":
        return end, start, "directed"
    if direction == "forward":
        return start, end, "directed"
    return start, end, direction


def check_direction_conflicts(edges: list[dict[str, Any]], issues: Issues) -> None:
    seen: dict[tuple[Any, ...], str] = {}
    directed: dict[tuple[str, str, str], str] = {}
    undirected: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for edge in edges:
        start, end = endpoint_text(edge["from"]), endpoint_text(edge["to"])
        kind, direction = edge["kind"], edge["direction"]
        exact = (kind, start, end, direction)
        if exact in seen:
            issues.add("error", "duplicate_connection", f"与 {seen[exact]} 的端点、类型和方向完全重复。", edge["id"])
        else:
            seen[exact] = edge["id"]
        a, b, mode = actual_orientation(edge)
        if mode == "directed":
            key = (kind, a, b)
            reverse_key = (kind, b, a)
            if reverse_key in directed:
                issues.add("error", "direction_conflict", f"与 {directed[reverse_key]} 的实际方向相反。", edge["id"])
            directed.setdefault(key, edge["id"])
        pair = (kind, tuple(sorted((start, end)))[0], tuple(sorted((start, end)))[1])
        undirected[pair].append(edge)
    for group in undirected.values():
        if len(group) > 1 and any(e["direction"] == "bidirectional" for e in group):
            directed_others = [e for e in group if e["direction"] in {"forward", "reverse"}]
            if directed_others:
                issues.add("error", "direction_conflict", f"同端口的双向与单向定义并存：{', '.join(e['id'] for e in group)}。", directed_others[0]["id"])


def component_edge_direction(edge: dict[str, Any]) -> tuple[str, str] | None:
    start, end = edge["from"]["component"], edge["to"]["component"]
    if edge["direction"] == "forward":
        return start, end
    if edge["direction"] == "reverse":
        return end, start
    return None


def has_path(adjacency: dict[str, set[str]], start: str, goal: str, excluded: set[tuple[str, str]] | None = None) -> bool:
    excluded = excluded or set()
    stack, visited = [start], set()
    while stack:
        node = stack.pop()
        if node == goal:
            return True
        if node in visited:
            continue
        visited.add(node)
        for nxt in sorted(adjacency.get(node, set())):
            if (node, nxt) not in excluded and nxt not in visited:
                stack.append(nxt)
    return False


def classify_topology(model: dict[str, Any], issues: Issues) -> None:
    edges = model["connections"]
    by_kind: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for edge in edges:
        by_kind[edge["kind"]].append(edge)
    for kind, group in by_kind.items():
        adjacency: dict[str, set[str]] = defaultdict(set)
        outgoing: dict[str, int] = defaultdict(int)
        incoming: dict[str, int] = defaultdict(int)
        pair_count: dict[tuple[str, str], int] = defaultdict(int)
        for edge in group:
            oriented = component_edge_direction(edge)
            if oriented:
                a, b = oriented
                adjacency[a].add(b)
                outgoing[a] += 1
                incoming[b] += 1
                pair_count[(a, b)] += 1
            elif edge["direction"] == "bidirectional":
                a, b = edge["from"]["component"], edge["to"]["component"]
                adjacency[a].add(b)
                adjacency[b].add(a)
        for edge in group:
            tags: list[str] = []
            oriented = component_edge_direction(edge)
            if oriented:
                a, b = oriented
                if pair_count[(a, b)] > 1:
                    tags.append("parallel_direct")
                if outgoing[a] > 1 or incoming[b] > 1:
                    tags.append("parallel_branch")
                if a == b or has_path(adjacency, b, a, {(a, b)}):
                    tags.append("loop")
            elif edge["direction"] == "bidirectional":
                tags.append("loop")
            if not tags:
                tags.append("serial")
            edge["topology"] = list(dict.fromkeys(tags))
            if "loop" in tags:
                issues.add("info", "loop_detected", f"{FLOW_STYLE.get(kind, {'label': kind})['label']}包含回路；需按原资料核对方向。", edge["id"])


def apply_changes(original: dict[str, Any], changes_raw: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    modified = copy.deepcopy(original)
    changes = changes_raw.get("changes") if isinstance(changes_raw, dict) else changes_raw
    if changes is None:
        changes = []
    if not isinstance(changes, list):
        raise PipelineError("invalid_changes", "变更文件必须是数组或含 changes 数组的对象。")
    records: list[dict[str, Any]] = []
    for index, change in enumerate(changes, 1):
        if not isinstance(change, dict):
            raise PipelineError("invalid_change", f"第 {index} 项变更不是对象。")
        op = as_text(change.get("op"))
        reason = as_text(change.get("reason")) or "未提供理由"
        if op == "rename_component":
            cid, new_name = as_text(change.get("component_id")), as_text(change.get("new_name"))
            if not cid or not new_name:
                raise PipelineError("invalid_change", "rename_component 需要 component_id 和非空 new_name。")
            target = next((c for c in modified.get("components", []) if c.get("id") == cid), None)
            if target is None:
                raise PipelineError("unknown_change_target", f"改名目标不存在：{cid}")
            before = target.get("name")
            target["name"] = new_name
            records.append({"change_id": f"CHG{index:03d}", "op": op, "object_id": cid, "before": before, "after": new_name, "reason": reason, "status": "applied"})
        elif op == "disconnect":
            eid = as_text(change.get("connection_id"))
            if not eid:
                raise PipelineError("invalid_change", "disconnect 需要 connection_id。")
            target = next((e for e in modified.get("connections", []) if e.get("id") == eid), None)
            if target is None:
                raise PipelineError("unknown_change_target", f"断连目标不存在：{eid}")
            modified["connections"] = [e for e in modified["connections"] if e.get("id") != eid]
            records.append({"change_id": f"CHG{index:03d}", "op": op, "object_id": eid, "before": copy.deepcopy(target), "after": None, "reason": reason, "status": "applied"})
        else:
            raise PipelineError("unsupported_change", f"不支持的变更操作：{op or '缺失'}")
    return modified, records


def display_width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(char) in {"W", "F", "A"} else 1 for char in text)


def wrap_text(text: str, max_units: int) -> list[str]:
    lines: list[str] = []
    for paragraph in (text or "").splitlines() or [""]:
        current = ""
        for char in paragraph:
            if current and display_width(current + char) > max_units:
                lines.append(current)
                current = char
            else:
                current += char
        lines.append(current)
    return lines or [""]


def dom_id(prefix: str, raw_id: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_.-]+", "-", raw_id).strip("-") or "object"
    return f"{prefix}-{slug}-{hashlib.sha1(raw_id.encode('utf-8')).hexdigest()[:7]}"


def assign_port_sides(model: dict[str, Any]) -> None:
    scores: dict[str, dict[str, int]] = defaultdict(lambda: {"in": 0, "out": 0})
    for edge in model["connections"]:
        oriented = component_edge_direction(edge)
        if oriented:
            a, b = oriented
            start = edge["from"] if a == edge["from"]["component"] else edge["to"]
            end = edge["to"] if start is edge["from"] else edge["from"]
            scores[endpoint_text(start)]["out"] += 1
            scores[endpoint_text(end)]["in"] += 1
        elif edge["direction"] == "bidirectional":
            scores[endpoint_text(edge["from"])]["out"] += 1
            scores[endpoint_text(edge["to"])]["in"] += 1
    for comp in model["components"]:
        for port in comp["ports"]:
            if not port["side"]:
                score = scores[f"{comp['id']}.{port['id']}"]
                port["side"] = "E" if score["out"] >= score["in"] else "W"


def layout_model(model: dict[str, Any]) -> dict[str, Any]:
    assign_port_sides(model)
    comp_map = {c["id"]: c for c in model["components"]}
    for comp in model["components"]:
        side_counts = {side: sum(p["side"] == side for p in comp["ports"]) for side in "NSEW"}
        name_lines = wrap_text(comp["name"], 24)
        comp["_name_lines"] = name_lines
        comp["_w"] = 112 if comp["kind"] == "junction" else 196
        comp["_h"] = max(104, 62 + 20 * len(name_lines) + 22 * max(side_counts["E"], side_counts["W"], 1))
        if comp["kind"] == "junction":
            comp["_h"] = max(96, comp["_h"] - 20)
    adjacency: dict[str, list[str]] = defaultdict(list)
    for edge in model["connections"]:
        if edge["kind"] == "sequence":
            continue
        oriented = component_edge_direction(edge)
        if oriented:
            a, b = oriented
            if b not in adjacency[a]:
                adjacency[a].append(b)
    state: dict[str, int] = {}
    back_edges: set[tuple[str, str]] = set()
    topo: list[str] = []

    def visit(node: str) -> None:
        state[node] = 1
        for nxt in adjacency.get(node, []):
            if state.get(nxt) == 1:
                back_edges.add((node, nxt))
            elif not state.get(nxt):
                visit(nxt)
        state[node] = 2
        topo.append(node)

    for comp in model["components"]:
        if not state.get(comp["id"]):
            visit(comp["id"])
    ranks = {c["id"]: 0 for c in model["components"]}
    for node in reversed(topo):
        for nxt in adjacency.get(node, []):
            if (node, nxt) not in back_edges:
                ranks[nxt] = max(ranks[nxt], ranks[node] + 1)
    for comp in model["components"]:
        explicit_rank = comp["layout"].get("rank")
        if isinstance(explicit_rank, int) and not isinstance(explicit_rank, bool) and explicit_rank >= 0:
            ranks[comp["id"]] = explicit_rank
    columns: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for comp in model["components"]:
        columns[ranks[comp["id"]]].append(comp)
    for column in columns.values():
        column.sort(key=lambda c: (c["layout"].get("row", 10**6), model["components"].index(c)))
    max_rank = max(columns, default=0)
    node_gap_x = 292
    width = max(1320, 180 + (max_rank + 1) * 196 + max_rank * (node_gap_x - 196))
    column_bottoms: list[float] = []
    for rank in sorted(columns):
        y = 154.0
        x = 88.0 + rank * node_gap_x
        for row_index, comp in enumerate(columns[rank]):
            comp["_x"], comp["_y"] = x, y
            comp["_rank"], comp["_column_row"] = rank, row_index
            y += comp["_h"] + 58
        column_bottoms.append(y)
    apparatus_height = max(440, max(column_bottoms, default=300) + 34)
    edge_paths: dict[str, list[tuple[float, float]]] = {}
    for comp in model["components"]:
        for side in "NSEW":
            ports = [p for p in comp["ports"] if p["side"] == side]
            for index, port in enumerate(ports):
                fraction = (index + 1) / (len(ports) + 1)
                if side == "E":
                    x, y = comp["_x"] + comp["_w"], comp["_y"] + 52 + fraction * (comp["_h"] - 78)
                elif side == "W":
                    x, y = comp["_x"], comp["_y"] + 52 + fraction * (comp["_h"] - 78)
                elif side == "N":
                    x, y = comp["_x"] + fraction * comp["_w"], comp["_y"]
                else:
                    x, y = comp["_x"] + fraction * comp["_w"], comp["_y"] + comp["_h"]
                port["_x"], port["_y"] = x, y
    for index, edge in enumerate(model["connections"]):
        start_port = comp_map[edge["from"]["component"]]["ports"]
        end_port = comp_map[edge["to"]["component"]]["ports"]
        sp = next(p for p in start_port if p["id"] == edge["from"]["port"])
        ep = next(p for p in end_port if p["id"] == edge["to"]["port"])
        edge_paths[edge["id"]] = route_edge(sp, ep, apparatus_height, index)
    steps = sorted(model["steps"], key=lambda s: (s["order"] if isinstance(s["order"], int) else 10**9, s["id"]))
    step_columns = min(4, max(1, len(steps)))
    step_width, step_gap = 268, 30
    route_width = 88 * 2 + step_columns * step_width + (step_columns - 1) * step_gap
    width = max(width, route_width)
    route_top = apparatus_height + 84
    rows: list[list[dict[str, Any]]] = [steps[i:i + step_columns] for i in range(0, len(steps), step_columns)]
    y = route_top + 66
    for row in rows:
        line_map = {s["id"]: wrap_text(s["action"], 32) for s in row}
        row_height = max(96, max(46 + 19 * len(lines) for lines in line_map.values()))
        for column, step in enumerate(row):
            step["_lines"] = line_map[step["id"]]
            step["_x"] = 88 + column * (step_width + step_gap)
            step["_y"] = y
            step["_w"] = step_width
            step["_h"] = row_height
        y += row_height + 58
    legend_y = y + 10
    height = legend_y + 160
    return {
        "width": math.ceil(width), "height": math.ceil(height), "apparatus_height": apparatus_height,
        "route_top": route_top, "legend_y": legend_y, "edge_paths": edge_paths,
        "components": comp_map, "steps": {s["id"]: s for s in steps},
    }


def side_vector(side: str) -> tuple[float, float]:
    return {"E": (1.0, 0.0), "W": (-1.0, 0.0), "N": (0.0, -1.0), "S": (0.0, 1.0)}[side]


def simplify_points(points: list[tuple[float, float]]) -> list[tuple[float, float]]:
    result: list[tuple[float, float]] = []
    for point in points:
        point = (round(point[0], 2), round(point[1], 2))
        if result and point == result[-1]:
            continue
        if len(result) >= 2:
            a, b = result[-2], result[-1]
            if (abs(a[0] - b[0]) < 0.01 and abs(b[0] - point[0]) < 0.01) or (abs(a[1] - b[1]) < 0.01 and abs(b[1] - point[1]) < 0.01):
                result[-1] = point
                continue
        result.append(point)
    return result


def route_edge(sp: dict[str, Any], ep: dict[str, Any], apparatus_height: float, index: int) -> list[tuple[float, float]]:
    sx, sy, ex, ey = sp["_x"], sp["_y"], ep["_x"], ep["_y"]
    sv, ev = side_vector(sp["side"]), side_vector(ep["side"])
    s1, e1 = (sx + sv[0] * 22, sy + sv[1] * 22), (ex + ev[0] * 22, ey + ev[1] * 22)
    facing_horizontal = sp["side"] == "E" and ep["side"] == "W" and ex > sx or sp["side"] == "W" and ep["side"] == "E" and ex < sx
    facing_vertical = sp["side"] == "S" and ep["side"] == "N" and ey > sy or sp["side"] == "N" and ep["side"] == "S" and ey < sy
    if facing_horizontal:
        mid = (s1[0] + e1[0]) / 2
        points = [(sx, sy), s1, (mid, s1[1]), (mid, e1[1]), e1, (ex, ey)]
    elif facing_vertical:
        mid = (s1[1] + e1[1]) / 2
        points = [(sx, sy), s1, (s1[0], mid), (e1[0], mid), e1, (ex, ey)]
    else:
        bus_y = apparatus_height - 20 + (index % 4) * 12
        points = [(sx, sy), s1, (s1[0], bus_y), (e1[0], bus_y), e1, (ex, ey)]
    return simplify_points(points)


def segment_intersection(a: tuple[float, float], b: tuple[float, float], c: tuple[float, float], d: tuple[float, float]) -> tuple[float, float] | None:
    rx, ry = b[0] - a[0], b[1] - a[1]
    sx, sy = d[0] - c[0], d[1] - c[1]
    denominator = rx * sy - ry * sx
    if abs(denominator) < 1e-8:
        return None
    qx, qy = c[0] - a[0], c[1] - a[1]
    t = (qx * sy - qy * sx) / denominator
    u = (qx * ry - qy * rx) / denominator
    epsilon = 1e-6
    if epsilon < t < 1 - epsilon and epsilon < u < 1 - epsilon:
        return a[0] + t * rx, a[1] + t * ry
    return None


def crossing_checks(model: dict[str, Any], layout: dict[str, Any], issues: Issues) -> list[dict[str, Any]]:
    crossings: list[dict[str, Any]] = []
    edges = model["connections"]
    seen: set[tuple[str, str, int, int]] = set()
    for i, first in enumerate(edges):
        for second in edges[i + 1:]:
            p1, p2 = layout["edge_paths"][first["id"]], layout["edge_paths"][second["id"]]
            for a_index, (a, b) in enumerate(zip(p1, p1[1:])):
                for c_index, (c, d) in enumerate(zip(p2, p2[1:])):
                    point = segment_intersection(a, b, c, d)
                    if not point:
                        continue
                    key = (first["id"], second["id"], round(point[0]), round(point[1]))
                    if key in seen:
                        continue
                    seen.add(key)
                    row = {"code": "crossing_no_connection", "connection_ids": [first["id"], second["id"]], "x": round(point[0], 2), "y": round(point[1], 2), "connected": False}
                    crossings.append(row)
                    issues.add("info", "crossing_no_connection", f"连线 {first['id']} 与 {second['id']} 交叉；无共同端口或显式汇流节点，不画连接点。", None, connection_ids=[first["id"], second["id"]], x=round(point[0], 2), y=round(point[1], 2), connected=False)
    return crossings


def attr_name(key: str) -> str:
    if key.endswith("_"):
        key = key[:-1]
    return key.replace("_", "-")


def svg_element(tag: str, **attrs: Any) -> ET.Element:
    clean = {attr_name(key): str(value) for key, value in attrs.items() if value is not None}
    return ET.Element(f"{{{SVG_NS}}}{tag}", clean)


def add_svg(parent: ET.Element, tag: str, text: str | None = None, **attrs: Any) -> ET.Element:
    element = ET.SubElement(parent, f"{{{SVG_NS}}}{tag}", {attr_name(key): str(value) for key, value in attrs.items() if value is not None})
    if text is not None:
        element.text = text
    return element


def add_layer(root: ET.Element, layer_id: str, label: str) -> ET.Element:
    return add_svg(root, "g", id=layer_id, **{f"{{{INKSCAPE_NS}}}groupmode": "layer", f"{{{INKSCAPE_NS}}}label": label})


def add_text(parent: ET.Element, x: float, y: float, text: str, size: int = 15, anchor: str = "start", weight: str = "normal", fill: str = "#17232D", css_class: str | None = None) -> ET.Element:
    return add_svg(parent, "text", text, x=round(x, 2), y=round(y, 2), font_size=size, text_anchor=anchor, font_weight=weight, fill=fill, class_=css_class)


def add_multiline(parent: ET.Element, x: float, y: float, lines: list[str], size: int = 15, anchor: str = "middle", line_height: int = 19, fill: str = "#17232D", weight: str = "normal") -> ET.Element:
    text = add_text(parent, x, y, "", size, anchor, weight, fill)
    for index, line in enumerate(lines):
        tspan = add_svg(text, "tspan", line, x=round(x, 2), dy=0 if index == 0 else line_height)
        if index == 0:
            tspan.set("y", str(round(y, 2)))
    return text


def path_d(points: list[tuple[float, float]]) -> str:
    return "M " + " L ".join(f"{round(x, 2)} {round(y, 2)}" for x, y in points)


def label_anchor(points: list[tuple[float, float]]) -> tuple[float, float]:
    segments = [(math.dist(a, b), a, b) for a, b in zip(points, points[1:])]
    length, a, b = max(segments, key=lambda x: x[0])
    return (a[0] + b[0]) / 2, (a[1] + b[1]) / 2 - 8


def build_svg(model: dict[str, Any], layout: dict[str, Any], case_id: Any) -> bytes:
    width, height = layout["width"], layout["height"]
    root = svg_element("svg", width=width, height=height, viewBox=f"0 0 {width} {height}", version="1.1")
    root.set("role", "img")
    root.set("aria-labelledby", "diagram-title diagram-desc")
    add_svg(root, "title", model["title"], id="diagram-title")
    add_svg(root, "desc", "依据给定来源模型生成；仅端口和显式节点表示连接，交叉线不表示连接。case_id=" + str(case_id), id="diagram-desc")
    defs = add_svg(root, "defs")
    for kind, style in FLOW_STYLE.items():
        marker = add_svg(defs, "marker", id=f"arrow-{kind}", markerWidth=10, markerHeight=8, refX=9, refY=4, orient="auto", markerUnits="strokeWidth")
        add_svg(marker, "path", d="M 0 0 L 10 4 L 0 8 z", fill=style["color"])
    style = add_svg(root, "style")
    if platform.system() == "Windows":
        diagram_font = "'Microsoft YaHei'"
    elif platform.system() == "Darwin":
        diagram_font = "'PingFang SC'"
    else:
        diagram_font = "'Noto Sans CJK SC'"
    style.text = f"text{{font-family:{diagram_font}}}.component{{stroke:#334E5C;stroke-width:1.6}}.port{{stroke:#263742;stroke-width:1.3}}.edge{{fill:none;stroke-linecap:round;stroke-linejoin:round;stroke-width:2.2}}"
    background = add_layer(root, "layer-background", "背景与标题")
    add_svg(background, "rect", x=0, y=0, width=width, height=height, fill="#FFFFFF")
    add_text(background, 52, 48, model["title"], 27, weight="bold")
    add_text(background, 52, 78, "A  实验装置｜按声明端口连线；自动排位不表示实际空间方位", 15, fill="#52606D")
    add_svg(background, "line", x1=52, y1=102, x2=width - 52, y2=102, stroke="#D9E2EC", stroke_width=1)
    add_text(background, 52, layout["route_top"] + 8, "B  技术路线｜仅重排资料中已有步骤", 18, weight="bold")
    flow_layers = {kind: add_layer(root, f"layer-{kind}", style["label"]) for kind, style in FLOW_STYLE.items()}
    for edge in model["connections"]:
        style = FLOW_STYLE[edge["kind"]]
        group = add_svg(flow_layers[edge["kind"]], "g", id=dom_id("connection", edge["id"]), data_id=edge["id"], data_kind=edge["kind"], data_from=endpoint_text(edge["from"]), data_to=endpoint_text(edge["to"]), data_direction=edge["direction"], data_source=edge["source"])
        attrs: dict[str, Any] = {"d": path_d(layout["edge_paths"][edge["id"]]), "class": "edge", "stroke": style["color"], "stroke_dasharray": style["dash"]}
        if edge["direction"] == "forward":
            attrs["marker_end"] = f"url(#arrow-{edge['kind']})"
        elif edge["direction"] == "reverse":
            attrs["marker_start"] = f"url(#arrow-{edge['kind']})"
        elif edge["direction"] == "bidirectional":
            attrs["marker_start"] = attrs["marker_end"] = f"url(#arrow-{edge['kind']})"
        add_svg(group, "path", **attrs)
        if edge["label"]:
            x, y = label_anchor(layout["edge_paths"][edge["id"]])
            lines = wrap_text(edge["label"], 30)
            box_w = max(display_width(line) for line in lines) * 8.2 + 12
            box_h = len(lines) * 18 + 6
            add_svg(group, "rect", x=x - box_w / 2, y=y - 16, width=box_w, height=box_h, rx=4, fill="#FFFFFF", fill_opacity=0.94)
            add_multiline(group, x, y, lines, 13, fill=style["color"])
    component_layer = add_layer(root, "layer-components", "部件")
    for comp in model["components"]:
        group = add_svg(component_layer, "g", id=dom_id("component", comp["id"]), data_id=comp["id"], data_code=comp["code"], data_kind=comp["kind"], data_source=comp["source"])
        fill = {"optical": "#F2F8FC", "sensor": "#F6F3FA", "vessel": "#F0F8F5", "junction": "#FFF8E7"}.get(comp["kind"], "#F7F9FB")
        if comp["kind"] == "junction":
            add_svg(group, "rect", x=comp["_x"], y=comp["_y"], width=comp["_w"], height=comp["_h"], rx=12, fill=fill, class_="component", stroke_dasharray="4 3")
            add_svg(group, "circle", cx=comp["_x"] + comp["_w"] / 2, cy=comp["_y"] + comp["_h"] / 2, r=5, fill="#334E5C")
        else:
            add_svg(group, "rect", x=comp["_x"], y=comp["_y"], width=comp["_w"], height=comp["_h"], rx=10 if comp["kind"] in {"device", "optical"} else 3, fill=fill, class_="component")
        add_text(group, comp["_x"] + comp["_w"] / 2, comp["_y"] + 22, comp["code"], 12, "middle", "bold", "#52606D")
        add_multiline(group, comp["_x"] + comp["_w"] / 2, comp["_y"] + 43, comp["_name_lines"], 15, weight="bold")
        quantity = "数量未给出" if comp["quantity"] is None else f"数量 × {comp['quantity']}"
        add_text(group, comp["_x"] + comp["_w"] / 2, comp["_y"] + comp["_h"] - 10, quantity, 11, "middle", fill="#52606D")
    port_layer = add_layer(root, "layer-ports", "端口")
    for comp in model["components"]:
        for port in comp["ports"]:
            group = add_svg(port_layer, "g", id=dom_id("port", f"{comp['id']}.{port['id']}"), data_id=f"{comp['id']}.{port['id']}", data_component=comp["id"], data_port=port["id"], data_side=port["side"], data_side_origin=port["side_origin"], data_source=port["source"])
            add_svg(group, "circle", cx=port["_x"], cy=port["_y"], r=4.5, fill="#FFFFFF", class_="port")
            side = port["side"]
            if side == "E":
                add_text(group, port["_x"] - 8, port["_y"] + 4, port["label"], 11, "end")
            elif side == "W":
                add_text(group, port["_x"] + 8, port["_y"] + 4, port["label"], 11)
            elif side == "N":
                add_text(group, port["_x"], port["_y"] - 8, port["label"], 11, "middle")
            else:
                add_text(group, port["_x"], port["_y"] + 16, port["label"], 11, "middle")
    sequence_layer = flow_layers["sequence"]
    step_map = layout["steps"]
    for step in model["steps"]:
        for dep in step["depends_on"]:
            if dep not in step_map or step["id"] not in step_map:
                continue
            source, target = step_map[dep], step_map[step["id"]]
            start = (source["_x"] + source["_w"], source["_y"] + source["_h"] / 2)
            end = (target["_x"], target["_y"] + target["_h"] / 2)
            if end[0] > start[0]:
                mid = (start[0] + end[0]) / 2
                points = [start, (mid, start[1]), (mid, end[1]), end]
            else:
                bus_y = max(source["_y"] + source["_h"], target["_y"] + target["_h"]) + 18
                points = [start, (start[0] + 12, start[1]), (start[0] + 12, bus_y), (end[0] - 12, bus_y), (end[0] - 12, end[1]), end]
            add_svg(sequence_layer, "path", d=path_d(simplify_points(points)), class_="edge", stroke=FLOW_STYLE["sequence"]["color"], stroke_dasharray=FLOW_STYLE["sequence"]["dash"], marker_end="url(#arrow-sequence)", data_id=f"{dep}->{step['id']}", data_kind="sequence")
    route_layer = add_layer(root, "layer-route", "技术路线步骤")
    for step in sorted(model["steps"], key=lambda s: (s["order"], s["id"])):
        group = add_svg(route_layer, "g", id=dom_id("step", step["id"]), data_id=step["id"], data_order=step["order"], data_components=",".join(step["component_ids"]), data_source=step["source"])
        add_svg(group, "rect", x=step["_x"], y=step["_y"], width=step["_w"], height=step["_h"], rx=9, fill="#F7F9FB", stroke="#52606D", stroke_width=1.4)
        add_svg(group, "circle", cx=step["_x"] + 25, cy=step["_y"] + 25, r=15, fill="#334E5C")
        add_text(group, step["_x"] + 25, step["_y"] + 30, str(step["order"]), 13, "middle", "bold", "#FFFFFF")
        add_multiline(group, step["_x"] + step["_w"] / 2 + 9, step["_y"] + 25, step["_lines"], 14, weight="bold")
        add_text(group, step["_x"] + 12, step["_y"] + step["_h"] - 10, f"{step['id']}｜依赖：{', '.join(step['depends_on']) or '无'}", 11, fill="#687680")
    legend = add_layer(root, "layer-legend", "图例与备注")
    y = layout["legend_y"]
    add_svg(legend, "rect", x=52, y=y, width=width - 104, height=126, rx=8, fill="#FAFBFC", stroke="#D9E2EC")
    add_text(legend, 72, y + 25, "图例", 14, weight="bold")
    x = 140
    for kind, style in FLOW_STYLE.items():
        add_svg(legend, "line", x1=x, y1=y + 20, x2=x + 64, y2=y + 20, stroke=style["color"], stroke_width=2.2, stroke_dasharray=style["dash"], marker_end=f"url(#arrow-{kind})")
        add_text(legend, x + 78, y + 25, style["label"], 13)
        x += 235
    add_svg(legend, "line", x1=830, y1=y + 10, x2=890, y2=y + 32, stroke="#687680", stroke_width=1.5)
    add_svg(legend, "line", x1=830, y1=y + 32, x2=890, y2=y + 10, stroke="#687680", stroke_width=1.5)
    add_text(legend, 902, y + 25, "交叉无连接（不画圆点）", 13)
    add_text(legend, 72, y + 55, "方向：forward→终点；reverse→起点；bidirectional→双端；none→无箭头。端口 N/E/S/W 自动分配仅用于排版。", 12, fill="#52606D")
    add_text(legend, 72, y + 79, "拓扑：serial=串联；parallel_branch=分支/汇合；parallel_direct=同部件对多路径；loop=回路。", 12, fill="#52606D")
    add_text(legend, 72, y + 103, "仅转绘给定资料；未补充缺失实验参数。对象来源与对应关系详见 mapping_table.md / sources.json。", 12, fill="#52606D")
    ET.indent(root, space="  ")
    return b'<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(root, encoding="utf-8") + b"\n"


def mapping_outputs(model: dict[str, Any], md_path: Path, csv_path: Path) -> None:
    lines = ["# 部件—端口—连接—步骤对应表", "", "端口侧别为绘图布局；物理连接仅由部件 ID 与端口 ID 定义。", "", "## 部件与数量", "", "| 部件 ID | 编号 | 名称 | 类型 | 数量 | 来源 |", "|---|---|---|---|---:|---|"]
    for c in model["components"]:
        quantity = "未给出" if c["quantity"] is None else str(c["quantity"])
        lines.append(f"| {c['id']} | {c['code']} | {c['name']} | {c['kind']} | {quantity} | {c['source'] or '未给出'} |")
    lines += ["", "## 端口与连接", "", "| 端口 ID | 端口标注 | 侧别（绘图） | 连接 ID | 状态 | 来源 |", "|---|---|---|---|---|---|"]
    for c in model["components"]:
        for p in c["ports"]:
            state = "已连接" if p["connections"] else "悬空，未补线"
            lines.append(f"| {c['id']}.{p['id']} | {p['label']} | {p['side']}（{p['side_origin']}） | {', '.join(p['connections']) or '—'} | {state} | {p['source'] or '未给出'} |")
    lines += ["", "## 连接、流向与拓扑", "", "| 连接 ID | 分型 | 起点 | 终点 | 方向 | 标注 | 拓扑 | 来源 |", "|---|---|---|---|---|---|---|---|"]
    for e in model["connections"]:
        lines.append(f"| {e['id']} | {FLOW_STYLE.get(e['kind'], {'label': e['kind'] or '未给出'})['label']} | {endpoint_text(e['from'])} | {endpoint_text(e['to'])} | {e['direction']} | {e['label'] or '—'} | {', '.join(e['topology'])} | {e['source'] or '未给出'} |")
    lines += ["", "## 步骤与先后关系", "", "| 步骤 ID | 顺序 | 动作（按资料） | 关联部件 | 前置步骤 | 来源 |", "|---|---:|---|---|---|---|"]
    for s in sorted(model["steps"], key=lambda x: (x["order"] if isinstance(x["order"], int) else 10**9, x["id"])):
        lines.append(f"| {s['id']} | {s['order']} | {s['action']} | {', '.join(s['component_ids']) or '—'} | {', '.join(s['depends_on']) or '—'} | {s['source'] or '未给出'} |")
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    fields = ["row_type", "object_id", "component_id", "code", "name_or_action", "quantity", "port_id", "connection_id", "from", "to", "flow_type", "direction", "step_order", "depends_on", "topology", "status", "source"]
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        for c in model["components"]:
            writer.writerow({"row_type": "component", "object_id": c["id"], "component_id": c["id"], "code": c["code"], "name_or_action": c["name"], "quantity": c["quantity"] if c["quantity"] is not None else "未给出", "source": c["source"]})
            for p in c["ports"]:
                writer.writerow({"row_type": "port", "object_id": f"{c['id']}.{p['id']}", "component_id": c["id"], "port_id": p["id"], "name_or_action": p["label"], "connection_id": ";".join(p["connections"]), "status": "connected" if p["connections"] else "dangling", "source": p["source"]})
        for e in model["connections"]:
            writer.writerow({"row_type": "connection", "object_id": e["id"], "connection_id": e["id"], "from": endpoint_text(e["from"]), "to": endpoint_text(e["to"]), "flow_type": e["kind"], "direction": e["direction"], "name_or_action": e["label"], "topology": ";".join(e["topology"]), "source": e["source"]})
        for s in model["steps"]:
            writer.writerow({"row_type": "step", "object_id": s["id"], "name_or_action": s["action"], "component_id": ";".join(s["component_ids"]), "step_order": s["order"], "depends_on": ";".join(s["depends_on"]), "source": s["source"]})


def source_inventory(input_dir: Path, extra_paths: list[Path]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    paths = [p for p in sorted(input_dir.rglob("*")) if p.is_file() and not p.is_symlink()]
    for path in paths:
        records.append({"path": path.relative_to(input_dir).as_posix(), "role": "input", "bytes": path.stat().st_size, "sha256": sha256_file(path)})
    known_paths = {(input_dir / record["path"]).resolve() for record in records}
    for path in extra_paths:
        if path and path.exists() and path.resolve() not in known_paths:
            records.append({"path": str(path), "role": "explicit_model_or_changes", "bytes": path.stat().st_size, "sha256": sha256_file(path)})
            known_paths.add(path.resolve())
    return records


def pixel_data(image: Any) -> Iterable[Any]:
    if hasattr(image, "get_flattened_data"):
        return image.get_flattened_data()
    return image.getdata()


def export_and_verify(svg_path: Path, png_path: Path, pdf_path: Path, work_dir: Path, issues: Issues) -> dict[str, Any]:
    report: dict[str, Any] = {"generated_at": utc_now(), "versions": {"python": platform.python_version()}, "svg": {}, "png": {}, "pdf": {}, "ok": False}
    svg_bytes = svg_path.read_bytes()
    root = ET.fromstring(svg_bytes)
    layers = root.findall(f".//{{{SVG_NS}}}g[@{{{INKSCAPE_NS}}}groupmode='layer']")
    text_nodes = root.findall(f".//{{{SVG_NS}}}text")
    ids = [node.get("id") for node in root.iter() if node.get("id")]
    duplicate_xml_ids = sorted({x for x in ids if ids.count(x) > 1})
    report["svg"] = {"bytes": len(svg_bytes), "sha256": hashlib.sha256(svg_bytes).hexdigest(), "width": root.get("width"), "height": root.get("height"), "viewBox": root.get("viewBox"), "layer_ids": [x.get("id") for x in layers], "text_elements": len(text_nodes), "duplicate_xml_ids": duplicate_xml_ids, "xml_reopen": True}
    if duplicate_xml_ids:
        issues.add("error", "duplicate_xml_id", "SVG XML id 重复：" + ", ".join(duplicate_xml_ids))
    try:
        import cairosvg
        report["versions"]["CairoSVG"] = cairosvg.__version__
        width = math.ceil(float(root.get("width")))
        height = math.ceil(float(root.get("height")))
        cairosvg.svg2png(bytestring=svg_bytes, write_to=str(png_path), output_width=width * 2, output_height=height * 2)
        cairosvg.svg2pdf(bytestring=svg_bytes, write_to=str(pdf_path))
    except Exception as exc:
        try:
            import resvg_py
            from PIL import Image
            width, height = (math.ceil(float(root.get(k))) for k in ("width","height"))
            png_path.write_bytes(resvg_py.svg_to_bytes(svg_string=svg_bytes.decode("utf8"), width=width*2, height=height*2))
            with Image.open(png_path) as image:
                raster = image.convert("RGBA")
                canvas = Image.new("RGB", image.size, "white")
                canvas.paste(raster, mask=raster.getchannel("A"))
                canvas.save(pdf_path, "PDF", resolution=192, quality=98, subsampling=0)
            report["fallback"] = {"renderer":"resvg-py", "pdf":"raster", "reason":type(exc).__name__}
            issues.add("warning","raster_pdf","Cairo 不可用，PDF 为栅格预览。若要求矢量 PDF，必须另行导出。")
        except Exception as fallback:
            raise PipelineError("export_failed", f"CairoSVG: {exc}; fallback: {fallback}", 3) from fallback
    try:
        from PIL import Image, ImageStat
        report["versions"]["Pillow"] = __import__("PIL").__version__
        with Image.open(png_path) as image:
            image.verify()
        with Image.open(png_path) as image:
            rgb = image.convert("RGB")
            stat = ImageStat.Stat(rgb)
            extrema = rgb.getextrema()
            nonwhite = sum(1 for pixel in pixel_data(rgb.resize((min(500, rgb.width), min(500, rgb.height)))) if min(pixel) < 245)
            sample_total = min(500, rgb.width) * min(500, rgb.height)
            border = list(pixel_data(rgb.crop((0, 0, rgb.width, 2)))) + list(pixel_data(rgb.crop((0, rgb.height - 2, rgb.width, rgb.height))))
            border_ink = sum(1 for pixel in border if min(pixel) < 235)
            report["png"] = {"format": image.format, "width": rgb.width, "height": rgb.height, "bytes": png_path.stat().st_size, "sha256": sha256_file(png_path), "channel_extrema": extrema, "nonwhite_sample_fraction": round(nonwhite / sample_total, 6), "top_bottom_border_ink_pixels": border_ink, "reopen": True}
            if nonwhite == 0:
                issues.add("error", "blank_png", "PNG 重开后为空白。")
            if border_ink:
                issues.add("warning", "png_border_ink", "PNG 顶/底边界存在非白像素，需人工核对裁切。")
    except Exception as exc:
        raise PipelineError("png_verification_failed", f"PNG 重开校验失败：{exc}", 3) from exc
    if not pdf_path.read_bytes().startswith(b"%PDF-"):
        raise PipelineError("invalid_pdf", "PDF 文件头无效。", 3)
    report["pdf"] = {"bytes": pdf_path.stat().st_size, "sha256": sha256_file(pdf_path), "header": "%PDF", "deep_reopen": False}
    try:
        import pymupdf
        report["versions"]["PyMuPDF"] = pymupdf.VersionBind
        with pymupdf.open(pdf_path) as document:
            page = document[0]
            text = page.get_text()
            pix = page.get_pixmap(matrix=pymupdf.Matrix(1, 1), alpha=False)
            samples = pix.samples
            nonwhite = sum(1 for index in range(0, len(samples), pix.n) if min(samples[index:index + 3]) < 245)
            report["pdf"].update({"deep_reopen": True, "page_count": document.page_count, "page_width_pt": round(page.rect.width, 2), "page_height_pt": round(page.rect.height, 2), "selectable_text_characters": len(text.strip()), "nonwhite_pixel_fraction": round(nonwhite / max(1, pix.width * pix.height), 6)})
            if document.page_count != 1:
                issues.add("error", "pdf_page_count", f"PDF 页数为 {document.page_count}，预期单页。")
            if nonwhite == 0:
                issues.add("error", "blank_pdf", "PDF 页面渲染为空白。")
            if not text.strip():
                issues.add("warning", "pdf_text_not_selectable", "PDF 未提取到可选文本，需检查字体。")
    except ImportError:
        issues.add("warning", "pdf_deep_check_unavailable", "缺少 PyMuPDF；PDF 仅完成文件头检查，未完成重开与页面渲染。")
    except Exception as exc:
        raise PipelineError("pdf_verification_failed", f"PDF 重开校验失败：{exc}", 3) from exc
    min_font_at_1000 = 11 * 1000 / width
    report["small_size_check"] = {"reference_width_px": 1000, "minimum_declared_font_px": round(min_font_at_1000, 2), "method": "按最小 SVG 字号等比缩放；不替代人工语义审阅"}
    if min_font_at_1000 < 7:
        issues.add("warning", "small_text", "1000 px 宽预览时最小文字小于 7 px，建议人工放大核对。")
    report["ok"] = not issues.errors
    return report


def output_files(output_dir: Path) -> list[dict[str, Any]]:
    files = []
    for path in sorted(output_dir.rglob("*")):
        if path.is_file() and path.name != "result.json" and not path.is_symlink():
            files.append({"path": path.relative_to(output_dir).as_posix(), "bytes": path.stat().st_size, "sha256": sha256_file(path)})
    return files


def base_result(case: dict[str, Any] | None) -> dict[str, Any]:
    return {"case_id": case.get("case_id") if case else None, "output_contract": copy.deepcopy(case.get("output_contract")) if case else None}


def discover_model(case: dict[str, Any], input_dir: Path, explicit: Path | None) -> tuple[dict[str, Any], Path | None]:
    if explicit:
        raw = read_json(explicit)
        if isinstance(raw, dict) and isinstance(raw.get("apparatus"), dict):
            raw = raw["apparatus"]
        return raw, explicit
    for key in ("apparatus_model", "diagram_model", "apparatus"):
        if isinstance(case.get(key), dict):
            return case[key], None
    candidates: list[tuple[Path, dict[str, Any]]] = []
    for path in sorted(input_dir.rglob("*.json")):
        if path.name == "case.json" or path.is_symlink():
            continue
        try:
            data = read_json(path)
        except PipelineError:
            continue
        if isinstance(data, dict) and isinstance(data.get("apparatus"), dict):
            data = data["apparatus"]
        if isinstance(data, dict) and any(key in data for key in ("components", "connections", "steps")):
            candidates.append((path, data))
    if not candidates:
        raise PipelineError("missing_model", "未发现结构化装置模型。请依据实际材料抽取 components/connections/steps 后用 --model 指定；不得从题名猜造。")
    if len(candidates) > 1:
        raise PipelineError("ambiguous_models", "发现多个候选模型，需显式选择：" + ", ".join(str(path.relative_to(input_dir)) for path, _ in candidates))
    return candidates[0][1], candidates[0][0]


def human_confirmation(issues: Issues) -> list[str]:
    messages = []
    for code, text in [
        ("dangling_port", "悬空端口是否均为资料中的未使用端口"),
        ("missing_quantity", "未给出的部件数量"),
        ("missing_source", "缺失的来源定位"),
        ("unassociated_component", "未关联部件是否漏项"),
        ("small_text", "小尺寸文字可读性"),
        ("pdf_text_not_selectable", "PDF 字体与文本可选择性"),
        ("pdf_deep_check_unavailable", "PDF 重开和页面渲染"),
        ("png_border_ink", "图稿边界是否裁切"),
    ]:
        if any(item["code"] == code for item in issues.items):
            messages.append(text)
    return messages


def run(args: argparse.Namespace) -> int:
    input_dir, work_dir, output_dir = Path(args.input), Path(args.work), Path(args.output)
    work_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)
    case: dict[str, Any] | None = None
    sources: list[dict[str, Any]] = []
    change_records: list[dict[str, Any]] = []
    issues = Issues()
    try:
        case = read_json(input_dir / "case.json")
        if not isinstance(case, dict):
            raise PipelineError("invalid_case", "case.json 顶层必须是对象。")
        if "case_id" not in case or "output_contract" not in case:
            raise PipelineError("invalid_case_contract", "case.json 必须包含 case_id 和 output_contract；不得重建或裁减 output_contract。")
        task_path = input_dir / "task.md"
        if not task_path.is_file():
            raise PipelineError("missing_task", f"缺少 {task_path}")
        task_path.read_text(encoding="utf-8-sig")
        result = base_result(case)
        result.update({"status": "failed", "error": {"code": "pipeline_incomplete", "message": "流程尚未完成；若此状态保留则本次执行未完成。"}, "generated_at": utc_now(), "versions": {"script": SCRIPT_VERSION, "python": platform.python_version()}})
        write_json(output_dir / "result.json", result)
        explicit_model = Path(args.model) if args.model else None
        explicit_changes = Path(args.changes) if args.changes else None
        raw_model, model_path = discover_model(case, input_dir, explicit_model)
        original = copy.deepcopy(raw_model)
        write_json(output_dir / "original/source_model.json", original)
        if explicit_changes:
            changes_raw = read_json(explicit_changes)
            write_json(output_dir / "original/changes.requested.json", changes_raw)
            baseline_model, baseline_issues = normalize_model(original)
            if baseline_issues.errors:
                raise PipelineError("invalid_original", "变更前模型本身含错误，不能据此局部修改；详见原始输入。", 2)
            baseline_layout = layout_model(baseline_model)
            modified = copy.deepcopy(original)
            for comp in modified.get("components", []):
                baseline_comp = baseline_layout["components"].get(comp.get("id"))
                if not baseline_comp:
                    continue
                if not isinstance(comp.get("layout"), dict):
                    comp["layout"] = {}
                comp_layout = comp["layout"]
                comp_layout["rank"] = baseline_comp["_rank"]
                comp_layout["row"] = baseline_comp["_column_row"]
                for port in comp.get("ports", []):
                    baseline_port = next((p for p in baseline_comp["ports"] if p["id"] == port.get("id")), None)
                    if baseline_port:
                        port["side"] = baseline_port["side"]
                        port["side_origin"] = "layout_preserved" if baseline_port["side_origin"] != "given" else "given"
            modified, change_records = apply_changes(modified, changes_raw)
        else:
            modified, change_records = original, []
        write_json(work_dir / "diagram_model.input.json", modified)
        model, issues = normalize_model(modified)
        write_json(work_dir / "diagram_model.normalized.json", model)
        write_json(output_dir / "changes.json", {"changes": change_records, "layout_policy": "局部变更继承原图自动排位与端口侧别；这些字段仅用于版式。", "unchanged": "未列出的对象、ID、来源和实验参数保持输入值。"})
        sources = source_inventory(input_dir, [p for p in (model_path, explicit_changes) if p is not None])
        write_json(output_dir / "sources.json", {"sources": sources, "note": "对象级定位见 mapping_table.md；哈希对应实际读取文件。"})
        layout = layout_model(model) if not issues.errors else None
        if layout:
            crossings = crossing_checks(model, layout, issues)
        else:
            crossings = []
        validation = {"generated_at": utc_now(), "status": "failed" if issues.errors else ("completed_with_warnings" if issues.warnings else "completed"), "counts": {"errors": len(issues.errors), "warnings": len(issues.warnings), "info": len(issues.infos)}, "issues": issues.items, "crossings": crossings, "checks": ["部件/端口/连接/步骤 ID", "部件编号与步骤顺序", "数量", "端点与悬空端口", "方向冲突", "串并联与回路", "交叉无连接", "步骤依赖循环", "来源与漏关联"]}
        write_json(output_dir / "validation.json", validation)
        mapping_outputs(model, output_dir / "mapping_table.md", output_dir / "mapping_table.csv")
        if issues.errors:
            raise PipelineError("model_validation_failed", f"模型含 {len(issues.errors)} 个错误；已保留原稿、对应表和对象级定位，未导出成品。", 2)
        write_json(output_dir / "diagram_model.json", model)
        svg_path = output_dir / "apparatus_route.svg"
        svg_path.write_bytes(build_svg(model, layout, case["case_id"]))
        export_report = export_and_verify(svg_path, output_dir / "apparatus_route.png", output_dir / "apparatus_route.pdf", work_dir, issues)
        write_json(output_dir / "export_report.json", export_report)
        if issues.errors:
            validation.update({"generated_at": utc_now(), "status": "failed", "counts": {"errors": len(issues.errors), "warnings": len(issues.warnings), "info": len(issues.infos)}, "issues": issues.items})
            write_json(output_dir / "validation.json", validation)
            raise PipelineError("export_validation_failed", "导出后校验发现错误，详见 validation.json/export_report.json。", 3)
        validation = {"generated_at": utc_now(), "status": "completed_with_warnings" if issues.warnings else "completed", "counts": {"errors": 0, "warnings": len(issues.warnings), "info": len(issues.infos)}, "issues": issues.items, "crossings": crossings, "checks": validation["checks"] + ["SVG XML/图层/文本", "PNG 重开/像素/边界", "PDF 重开/单页/文本/像素", "小尺寸字号"]}
        write_json(output_dir / "validation.json", validation)
        status = "completed_with_warnings" if issues.warnings else "completed"
        limitations = ["自动布局与端口侧别只用于绘图，不表示实际装置空间方位。", "科学内容限定为输入模型及其来源；脚本不补全缺失参数。"]
        if any(x["code"] == "pdf_deep_check_unavailable" for x in issues.items):
            limitations.append("当前环境未完成 PDF 深度重开检查。")
        result = base_result(case)
        result.update({
            "status": status, "generated_at": utc_now(),
            "main_result": {"primary_file": "apparatus_route.svg", "formats": ["SVG", "PNG", "PDF"], "component_count": len(model["components"]), "connection_count": len(model["connections"]), "step_count": len(model["steps"]), "crossing_no_connection_count": len(crossings)},
            "files": output_files(output_dir), "sources": sources,
            "source_location": "mapping_table.md 与 diagram_model.json 的 source 字段",
            "validation": {"path": "validation.json", "errors": 0, "warnings": len(issues.warnings), "info": len(issues.infos)},
            "export": {"path": "export_report.json", "ok": export_report["ok"]},
            "uncertainties": [x for x in issues.warnings], "limitations": limitations,
            "versions": export_report["versions"] | {"script": SCRIPT_VERSION},
            "changes": change_records, "modification_record": "changes.json",
            "human_confirmation": human_confirmation(issues),
            "rollback": "original/source_model.json 为变更前模型；不使用 --changes 即可按原模型重生成。",
        })
        write_json(output_dir / "result.json", result)
        return 0
    except PipelineError as exc:
        result = base_result(case)
        result.update({"status": "failed", "generated_at": utc_now(), "error": {"code": exc.code, "message": str(exc)}, "files": output_files(output_dir), "sources": sources, "validation": {"path": "validation.json" if (output_dir / "validation.json").exists() else None, "errors": len(issues.errors), "warnings": len(issues.warnings)}, "uncertainties": issues.warnings, "limitations": ["本次未完成全部成品交付；不得将已有中间文件视为通过校验的图稿。"], "versions": {"script": SCRIPT_VERSION, "python": platform.python_version()}, "changes": change_records, "human_confirmation": human_confirmation(issues)})
        write_json(output_dir / "result.json", result)
        print(f"ERROR [{exc.code}] {exc}", file=sys.stderr)
        return exc.exit_code
    except Exception as exc:
        (work_dir / "error.log").write_text(traceback.format_exc(), encoding="utf-8")
        result = base_result(case)
        result.update({"status": "failed", "generated_at": utc_now(), "error": {"code": "unexpected_error", "message": f"{type(exc).__name__}: {exc}", "log": str(work_dir / "error.log")}, "files": output_files(output_dir), "sources": sources, "versions": {"script": SCRIPT_VERSION, "python": platform.python_version()}, "changes": change_records, "limitations": ["发生未预期执行错误，详见工作目录 error.log。"]})
        write_json(output_dir / "result.json", result)
        print(f"ERROR [unexpected_error] {type(exc).__name__}: {exc}", file=sys.stderr)
        return 4


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="将给定的非敏感装置模型转绘为分层 SVG、真实 PNG/PDF，并生成来源和校验记录。")
    parser.add_argument("--input", default="/input", help="包含 case.json、task.md 和实际材料的目录")
    parser.add_argument("--work", default="/app/work", help="临时工作目录")
    parser.add_argument("--output", default="/app/output", help="成品与 result.json 输出目录")
    parser.add_argument("--model", help="已按来源抽取的装置模型 JSON；缺省时自动发现唯一候选")
    parser.add_argument("--changes", help="仅含 rename_component/disconnect 的局部变更 JSON")
    return parser.parse_args(argv)


def main() -> None:
    raise SystemExit(run(parse_args()))


if __name__ == "__main__":
    main()
