"""Return a standalone JSON Schema for one agent operation."""
import json

from . import cli_protocol as cli
from .resources import ROOT

TOPICS = {"compose": "compose", "edit": "edit", "verify": "verification", "palette": "paletteBrief",
          "scene-ir": "sceneIR", "scene-ir-patch": "sceneIRPatch",
          "project": "project", "receipt": "receipt", "response": "response", "source-ref": "sourceRef"}


def _references(node):
    if isinstance(node, dict):
        if "$ref" in node:
            yield node["$ref"].removeprefix("#/$defs/")
        for child in node.values():
            yield from _references(child)
    elif isinstance(node, list):
        for child in node:
            yield from _references(child)


def contract(topic):
    directory = ROOT / "schemas" if (ROOT / "schemas").is_dir() else ROOT / "docs" / "schemas"
    source = json.loads((directory / "game-space-v2.schema.json").read_bytes())
    root = source["$defs"][TOPICS[topic]]
    definitions = {}
    pending = list(_references(root))
    while pending:
        name = pending.pop()
        if name not in definitions:
            definitions[name] = source["$defs"][name]
            pending.extend(_references(definitions[name]))
    return {"$schema": source["$schema"], **root, "$defs": definitions}


def run(args):
    schema = contract(args.topic)
    if args.json:
        return cli.response(schema)
    print(json.dumps(schema, ensure_ascii=False, indent=2))
    return 0
