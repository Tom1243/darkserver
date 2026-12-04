"""Look up stock dialogue responses in the catalog's native trigger rows."""
import re
from collections import defaultdict

from .text_encoding import decode_legacy_text


def matches_translation(original, source):
    original, source = original.strip(), str(source or "").strip()
    # Seed SQL snapshots can retain the escaped LF as a trailing literal n.
    return bool(source) and (original == source or (
        original == source + "n" and any("\uac00" <= char <= "\ud7a3" for char in source)))


def _fields(value):
    # Older SQL snapshots contain an 'n' and indentation for an escaped LF.
    value = re.sub(r"n(?=[ \t]+\w+\s*:)|(?<=\d)n$", "\n", str(value or ""))
    return [tuple(part.strip() for part in line.split(":", 1)) for line in
            value.replace("\\n", "\n").splitlines() if ":" in line]


def catalog_reply_index(entities):
    matches = defaultdict(list)
    for rid, entity in entities.items():
        if entity.get("table") != "Triggers":
            continue
        row = entity.get("data", {})
        if row.get("TriggerType") != "NPC":
            continue
        conditions = _fields(row.get("Conditions"))
        values = dict(conditions)
        if ("ConditionType", "AnsweredBy") not in conditions:
            continue
        script, answer = values.get("ScriptID", ""), values.get("AnswerID", "")
        if not (script.isdigit() and answer.isdigit()):
            continue
        actions = _fields(row.get("Actions"))
        match = {"trigger": rid, "conditions": row.get("Conditions"), "actions": row.get("Actions")}
        if len(conditions) == 3 and actions:
            action = actions[0][1]
            if actions == [("ActionType", action)] and action in {"Buy", "Sell", "SelectQuest", "QuestReward"}:
                match.update(action=action, target="")
            elif (actions[0][0] == "ActionType" and action in {"Ask", "AskDynamic"}
                  and len(actions) == 2 and actions[1][0] == "ScriptID" and actions[1][1].isdigit()):
                match.update(action=action, target=actions[1][1])
        matches[(decode_legacy_text(row.get("NPC")), script, int(answer))].append(match)
    return matches


def script_branches(index, entity):
    authored = entity.get("studio_dialogue", {})
    if "branches" in authored:
        return authored["branches"]
    row = entity.get("data", {})
    key = decode_legacy_text(row.get("OwnerID")), str(row.get("ScriptID"))
    result = []
    for number, _ in enumerate(entity.get("dialogue_model", {}).get("content_segments", []), 1):
        matches = index.get((*key, number), [])
        if len(matches) == 1 and "action" in matches[0]:
            branch = {k: matches[0][k] for k in ("action", "target")}
        else:
            branch = {"action": "Inspect native triggers" if matches else "No mapped trigger", "target": ""}
        result.append({**branch, "source_triggers": list(matches)})
    return result
