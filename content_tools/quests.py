"""Read-only quest/event XML modeling helpers for development tooling."""

from __future__ import annotations

import hashlib
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any


ACTIVE_QUEST_XML = {"data/SimpleGQuest.xml", "data/EventGQuest.xml", "data/EventCheckPoint.xml"}
QUEST_PHASES = ("Happen", "Complete", "Fail", "Reward")
DEFAULT_PHASE_LOGIC = {"Happen": "sequence", "Complete": "sequence", "Fail": "or", "Reward": "sequence"}


def _decode_xml(raw: bytes) -> tuple[str, str]:
    """Decode common legacy encodings, preferring actual UTF-8 over stale declarations."""
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig"), "utf-8-sig"
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        pass

    declaration = re.search(rb"<\?xml[^>]*encoding\s*=\s*['\"]([^'\"]+)", raw[:256], re.I)
    declared = declaration.group(1).decode("ascii", "replace") if declaration else "unknown"
    normalized = declared.lower().replace("_", "-")
    if normalized in {"euc-kr", "ks-c-5601-1987", "ks_c_5601-1987"}:
        candidates = ["cp949", "euc-kr"]
    elif normalized in {"iso-8859-1", "latin1", "us-ascii"}:
        # These old quest files often carry a Latin-1 declaration while the
        # bytes are actually Korean CP949; try that game encoding first.
        candidates = ["cp949", declared]
    else:
        candidates = [declared, "cp949"]
    for encoding in candidates:
        try:
            return raw.decode(encoding), encoding
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("latin1"), "latin1-fallback"


def _element_registry(server_root: Path) -> tuple[set[str], str]:
    """Resolve the tags registered by the server's GQuestElementFactory."""
    source = server_root / "src/server/gameserver/GQuestElement.cpp"
    factory = source.read_text(encoding="latin1") if source.is_file() else ""
    symbols = set(re.findall(r"addProtoType\(&g_(\w+)Element\)", factory))
    supported: set[str] = set()
    base = server_root / "src/server/gameserver"
    for symbol in symbols:
        for path in list(base.glob("GQuest*Element.h")) + list(base.glob("GQuest*Element.cpp")):
            text = path.read_text(encoding="latin1")
            if not re.search(rf"\bg_{re.escape(symbol)}Element\b", text):
                continue
            tag = re.search(r"getElementName\s*\([^)]*\)[^{]*\{[^}]*return\s+\"([^\"]+)\"", text, re.S)
            if tag:
                supported.add(tag.group(1))
            else:
                constructor = re.search(rf"\bg_{re.escape(symbol)}Element\s*\(\s*\"([^\"]+)\"\s*\)", text)
                supported.add(constructor.group(1) if constructor else symbol)
            break
    return supported, "src/server/gameserver/GQuestElement.cpp"


def _tree(node: ET.Element, supported: set[str], ordinal: int = 1, classify: bool = True) -> dict[str, Any]:
    tag = str(node.tag)
    value: dict[str, Any] = {
        "tag": tag,
        "attributes": dict(node.attrib),
        "text": (node.text or "").strip(),
        "children": [_tree(child, supported, i, classify) for i, child in enumerate(list(node), 1)],
    }
    if classify and tag not in {"Happen", "Complete", "Fail", "Reward"}:
        value["server_support"] = "verified" if tag in supported else "unresolved"
    if "index" in node.attrib:
        value["index"] = node.attrib["index"]
    else:
        value["source_order"] = ordinal
    return value


def _flatten(node: ET.Element, supported: set[str], phase: str, output: list[dict[str, Any]]) -> None:
    for ordinal, child in enumerate(list(node), 1):
        if child.tag in QUEST_PHASES:
            continue
        output.append({
            "phase": phase,
            "type": str(child.tag),
            "index": child.attrib.get("index", str(ordinal)),
            "attributes": dict(child.attrib),
            "text": (child.text or "").strip(),
            "server_support": "verified" if child.tag in supported else "unresolved",
        })
        _flatten(child, supported, phase, output)


def _quest_model(path: Path, relative: str, quest: ET.Element, duplicate_index: int,
                 supported: set[str], encoding: str, active: bool) -> dict[str, Any]:
    quest_id = quest.attrib.get("id")
    title = next(((n.text or "").strip() for n in quest if n.tag in {"Title", "Name"}), "")
    description = next(((n.text or "").strip() for n in quest if n.tag in {"Description", "Desc"}), "")
    phase_nodes = {node.tag: node for node in quest if node.tag in QUEST_PHASES}
    phases: dict[str, Any] = {}
    for phase in QUEST_PHASES:
        node = phase_nodes.get(phase)
        if node is None:
            phases[phase.lower()] = {"present": False, "logic": DEFAULT_PHASE_LOGIC[phase], "elements": []}
            continue
        logic = node.attrib.get("type", DEFAULT_PHASE_LOGIC[phase]).lower()
        phases[phase.lower()] = {
            "present": True,
            "logic": logic,
            "logic_status": "verified" if logic in {"sequence", "and", "or"} else "unresolved",
            "attributes": dict(node.attrib),
            "elements": [_tree(child, supported, i, True) for i, child in enumerate(list(node), 1)],
        }

    prerequisites = []
    happen = phase_nodes.get("Happen")
    if happen is not None:
        for node in happen.iter("CompleteQuest"):
            if node.attrib.get("id"):
                prerequisites.append({"quest_id": node.attrib["id"], "source": "Happen/CompleteQuest/@id",
                                      "status": "verified"})

    actions: list[dict[str, Any]] = []
    for phase, node in phase_nodes.items():
        _flatten(node, supported, phase.lower(), actions)
    interactions = [a for a in actions if a["type"] == "SayNPC"]
    npc_interactions = [{"npc_id": a["attributes"].get("target"), "name": a["attributes"].get("name"),
                         "phase": a["phase"], "index": a["index"], "status": "verified",
                         "evidence": "SayNPC/@target"} for a in interactions]
    starting_npcs = []
    ending_npcs = []
    if interactions:
        for interaction, role_list, role in ((interactions[0], starting_npcs, "first SayNPC step"),
                                              (interactions[-1], ending_npcs, "last SayNPC step")):
            npc_id = interaction["attributes"].get("target")
            if npc_id:
                role_list.append({"npc_id": npc_id, "status": "inferred", "evidence": role})

    dialogue = []
    for node in quest.iter():
        if node.tag in {"Script", "SayNPC", "CompleteMessage", "FailMessage", "Title", "Description", "Desc"}:
            text = (node.text or "").strip()
            if text:
                dialogue.append({"tag": str(node.tag), "text": text, "attributes": dict(node.attrib),
                                 "delivery": "client_quest_xml"})

    quest_entity_id = f"xml-quest:{relative}:{quest_id or 'missing'}"
    if duplicate_index > 1:
        quest_entity_id += f":duplicate-{duplicate_index}"
    complete = phases["complete"]
    return {
        "entity_id": quest_entity_id,
        "id": quest_id,
        "name": title,
        "description": description,
        "source": relative,
        "source_status": "runtime_active" if active else "dormant_or_legacy",
        "source_status_evidence": ("GQuestInfoManager::load lists this file" if relative in {"data/SimpleGQuest.xml", "data/EventGQuest.xml"}
                                   else "GQuestCheckPoint::load reads this file" if relative == "data/EventCheckPoint.xml"
                                   else "file is not in an active server quest/event loader list"),
        "encoding": encoding,
        "attributes": dict(quest.attrib),
        "eligibility": phases["happen"],
        "prerequisites": prerequisites,
        "starting_npcs": starting_npcs,
        "ending_npcs": ending_npcs,
        "npc_interactions": npc_interactions,
        "objectives": complete["elements"],
        "completion_conditions": complete,
        "failure_conditions": phases["fail"],
        "rewards": phases["reward"],
        "event_actions": actions,
        "dialogue": dialogue,
        "raw_xml": _tree(quest, supported, classify=False),
    }


def parse_quest_documents(server_root: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]], set[str], str]:
    """Return all quest/event XML sources and normalized quest models.

    Candidate sources include active files, backup/test/versioned variants,
    and event checkpoint XML. Parse failures are represented as source records
    so dormant and incomplete material remains visible to tooling.
    """
    data_dir = server_root / "data"
    supported, registry_source = _element_registry(server_root)
    documents: list[dict[str, Any]] = []
    models: list[dict[str, Any]] = []
    duplicate_ids: dict[tuple[str, str], int] = {}
    candidates = sorted(path for path in data_dir.rglob("*") if path.is_file()
                        and ".xml" in path.name.lower()
                        and any(token in path.name.lower() for token in ("quest", "event", "checkpoint")))
    for path in candidates:
        relative = path.relative_to(server_root).as_posix()
        source_id = f"quest-source:{relative}"
        active = relative in ACTIVE_QUEST_XML
        document: dict[str, Any] = {
            "entity_id": source_id,
            "path": relative,
            "status": "runtime_active" if active else "dormant_or_legacy",
            "status_evidence": ("GQuestInfoManager::load lists this file" if relative in {"data/SimpleGQuest.xml", "data/EventGQuest.xml"}
                                else "GQuestCheckPoint::load reads this file" if relative == "data/EventCheckPoint.xml"
                                else "not listed by active server quest/event loaders"),
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }
        try:
            text, encoding = _decode_xml(path.read_bytes())
            text = re.sub(r"^\ufeff", "", text)
            text = re.sub(r"(<\?xml[^>]*encoding\s*=\s*['\"])[^'\"]+(['\"])", r"\1utf-8\2", text, count=1, flags=re.I)
            root = ET.fromstring(text)
        except (ET.ParseError, UnicodeError, ValueError) as exc:
            document.update({"parse_status": "unresolved", "parse_error": str(exc)})
            documents.append(document)
            continue

        quests = root.findall(".//Quest")
        event_records = [{"tag": str(child.tag), "attributes": dict(child.attrib),
                          "text": (child.text or "").strip(),
                          "source_order": index}
                         for index, child in enumerate(list(root), 1) if child.tag != "Quest"]
        document.update({"parse_status": "parsed", "encoding": encoding,
                         "root_tag": str(root.tag), "quest_ids": [q.attrib.get("id") for q in quests],
                         "quest_count": len(quests), "event_records": event_records,
                         "empty": not bool(list(root))})
        documents.append(document)
        occurrences: dict[str | None, int] = {}
        for quest in quests:
            quest_id = quest.attrib.get("id")
            occurrences[quest_id] = occurrences.get(quest_id, 0) + 1
            model = _quest_model(path, relative, quest, occurrences[quest_id], supported, encoding, active)
            models.append(model)
    return documents, models, supported, registry_source
