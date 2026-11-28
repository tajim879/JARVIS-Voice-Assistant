"""Part 11 JSON plugin -> .jsr migration. The original files are never modified or deleted."""
import json
import os
import shutil
import tempfile
from typing import Dict, List, Tuple

from .builder import build_package
from .declarative import parse_tool
from . import spec


def plugin_to_package_dir(plugin: dict, dest: str) -> Tuple[str, List[str]]:
    """Writes manifest.json + tools.json for one legacy plugin. Returns (extension id, warnings)."""
    tool = parse_tool(plugin)                       # reuses the Part 11 rules (+ literal host requirement)
    if not spec.HOST_RE.match(tool.host):
        raise ValueError("host %r cannot be migrated: JSR only allows domain names, not IP addresses or local names" % tool.host)
    warnings = []
    if any(k.lower() in ("authorization", "x-api-key", "api-key") for k in tool.headers) and not all("{{secret:" in v for v in tool.headers.values()):
        warnings.append("a secret appears to be stored in plain text in the headers; replace it with {{secret:NAME}} and store the value in Security Center")
    ext_id = "legacy." + tool.name.replace("_", "-")
    manifest = {
        "formatVersion": 1, "id": ext_id, "name": tool.name.replace("_", " ").title(), "version": "1.0.0",
        "description": tool.description[:500], "author": "Migrated from a Part 11 plugin", "minJarvisVersion": "12.0.0",
        "platforms": sorted(spec.PLATFORMS), "category": "utilities", "legacy": True,
        "entry": {"runtime": "declarative-http", "file": "tools.json"},
        "permissions": [{"id": "network.http", "reason": "Calls %s exactly as the original plugin did" % tool.host}],
        "network": {"hosts": [tool.host]},
        "tools": [{"name": tool.name, "description": tool.description,
                   "parameters": {p.name: {"type": p.type, "description": p.description} for p in tool.params},
                   "required": tool.required}],
    }
    os.makedirs(dest, exist_ok=True)
    with open(os.path.join(dest, "manifest.json"), "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
    with open(os.path.join(dest, "tools.json"), "w", encoding="utf-8") as f:
        json.dump({"tools": [plugin]}, f, indent=2)
    return ext_id, warnings


def migrate_directory(plugins_dir: str, out_dir: str) -> Dict[str, dict]:
    """Converts every *.json plugin in `plugins_dir` into out_dir/<name>.jsr. Returns a per-file report."""
    os.makedirs(out_dir, exist_ok=True)
    report: Dict[str, dict] = {}
    for fn in sorted(os.listdir(plugins_dir)):
        if not fn.endswith(".json"):
            continue
        try:
            with open(os.path.join(plugins_dir, fn), encoding="utf-8") as f:
                plugin = json.load(f)
            with tempfile.TemporaryDirectory() as tmp:
                ext_id, warnings = plugin_to_package_dir(plugin, tmp)
                out = build_package(tmp, os.path.join(out_dir, fn[:-5] + ".jsr"))
            report[fn] = {"status": "migrated", "id": ext_id, "package": out, "warnings": warnings}
        except Exception as exc:
            report[fn] = {"status": "failed", "error": str(exc)}
    return report
