"""Lossless projections of story records. A tree node references existing fact IDs."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict

from . import signals

_LABELS = {
    "identity": "身份",
    "relationship": "关系",
    "alias": "别名",
    "voice": "口吻",
    "setting": "设定",
    "event": "事件",
}


def node_id(item):
    """Retain legacy state keys. Unrelated events never share a timeline by accident."""
    if item.get("node_id"):
        return item["node_id"]
    topic = item.get("topic", "")
    fields = [item["kind"], item["subject"], item.get("object", ""), topic]
    if item["kind"] in ("event", "alias", "preference") and not topic:
        fields.append(item["id"])
    return hashlib.blake2s(
        json.dumps(fields, ensure_ascii=False).encode(), digest_size=16
    ).hexdigest()


def _title(item, name):
    kind, topic = item["kind"], item.get("topic", "")
    if kind == "relationship":
        other = item["object"] if item["subject"] == name else item["subject"]
        return f"与{other}" + (f" · {topic}" if topic else "")
    if kind == "alias":
        return item["object"]
    if topic:
        return topic
    if kind == "event":
        value = item["value"]
        return value[:30] + ("…" if len(value) > 30 else "")
    return _LABELS[kind]


def build(items):
    """Index both sides of a relationship without duplicating its evidence or decisions."""
    index = defaultdict(lambda: defaultdict(dict))
    counts = defaultdict(int)
    pending = defaultdict(int)
    for item in sorted(
        items, key=lambda i: (i["revealed"], i["chapter"], i["paragraph"])
    ):
        kind = item["kind"]
        if item["status"] == "rejected" or kind not in _LABELS:
            continue
        names = [item["subject"]]
        if kind == "relationship":
            names.append(item["object"])
        key = node_id(item)
        for name in names:
            nodes = index[name][kind]
            if key not in nodes:
                nodes[key] = {"id": key, "title": _title(item, name), "ids": []}
            nodes[key]["ids"].append(item["id"])
            counts[name] += 1
            pending[name] += item["status"] == "pending"
    return [
        {
            "name": name,
            "count": counts[name],
            "pending": pending[name],
            "branches": [
                {"kind": kind, "nodes": list(reversed(branches[kind].values()))}
                for kind in _LABELS
                if kind in branches
            ],
        }
        for name, branches in sorted(
            index.items(), key=lambda pair: (-counts[pair[0]], pair[0])
        )
    ]


def relevance(item, terms):
    """Matching a character name by itself is not evidence for every past event."""
    value = item.get("topic", "") + " " + item["value"]
    for name in (item["subject"], item["object"]):
        if name:
            value = value.replace(name, " ")
    return min(3, len(terms & signals.phrases(value)))
