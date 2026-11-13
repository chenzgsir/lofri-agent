"""Adaptive capability preflight.

Fast path: known task with available tools -> no extra stage.
Standard path: new artifact type or missing capability -> one bounded check.
Deep path: long/multi-stage task -> larger step budget and explicit plan.
"""

from __future__ import annotations

import importlib.util
import re
from dataclasses import asdict, dataclass, field
from typing import Any

_TASK_ARTIFACT_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("pptx", ("pptx", "powerpoint", "slide deck", "slides", "presentation")),
    ("docx", ("docx", "word document", "word report")),
    ("xlsx", ("xlsx", "spreadsheet", "excel workbook")),
    ("research", ("research", "investigate", "survey", "sources/", "调研", "研究")),
    ("code", ("implement", "package", "module", "pytest", "test suite", "refactor")),
)
_DEEP_RE = re.compile(
    r"(multi-file|architecture|migration|end-to-end|long[- ]running|"
    r"multi[- ]stage|research|investigate|package with|test suite|"
    r"complex|multi[- ]file|调研|架构|迁移|多阶段)",
    re.IGNORECASE,
)


@dataclass
class InstallRecipe:
    package: str
    version: str
    module: str

    def as_dict(self) -> dict[str, str]:
        return {
            "package": self.package,
            "version": self.version,
            "module": self.module,
        }


_RECIPES: dict[str, list[InstallRecipe]] = {
    "pptx": [
        InstallRecipe(
            "python-pptx",
            "1.0.2",
            "pptx",
        ),
        InstallRecipe(
            "lxml",
            "6.1.3",
            "lxml",
        ),
        InstallRecipe(
            "pillow",
            "13.0.0",
            "PIL",
        ),
        InstallRecipe(
            "xlsxwriter",
            "3.3.1",
            "xlsxwriter",
        ),
        InstallRecipe(
            "typing-extensions",
            "4.15.0",
            "typing_extensions",
        ),
    ],
    "docx": [
        InstallRecipe(
            "python-docx",
            "1.1.2",
            "docx",
        ),
        InstallRecipe(
            "lxml",
            "6.1.3",
            "lxml",
        ),
        InstallRecipe(
            "typing-extensions",
            "4.15.0",
            "typing_extensions",
        ),
    ],
    "xlsx": [
        InstallRecipe(
            "openpyxl",
            "3.1.5",
            "openpyxl",
        ),
        InstallRecipe(
            "et-xmlfile",
            "2.0.0",
            "et_xmlfile",
        ),
    ],
}
_MODULE_FOR_PACKAGE = {
    "python-pptx": "pptx",
    "python-docx": "docx",
    "openpyxl": "openpyxl",
}


@dataclass
class CapabilityPlan:
    level: str
    artifact: str
    action: str
    required: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    install: list[dict[str, str]] = field(default_factory=list)
    recommended_max_steps: int = 12
    fallback: str = ""
    reason: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _probe(module: str) -> bool:
    return importlib.util.find_spec(module) is not None


def _artifact(goal: str) -> str:
    lower = goal.lower()
    for artifact, keywords in _TASK_ARTIFACT_RULES:
        if any(keyword in lower for keyword in keywords):
            return artifact
    return "general"


def _requirements(artifact: str) -> tuple[list[str], dict[str, str]]:
    if artifact == "pptx":
        return ["python-pptx"], {"pptx": "Markdown/HTML slide outline"}
    if artifact == "docx":
        return ["python-docx"], {"docx": "Markdown document"}
    if artifact == "xlsx":
        return ["openpyxl"], {"xlsx": "CSV workbook"}
    return [], {}


def preflight_task(goal: str) -> CapabilityPlan:
    artifact = _artifact(goal)
    required, fallbacks = _requirements(artifact)
    missing = (
        [
            item
            for item in required
            if not _probe(_MODULE_FOR_PACKAGE.get(item, item.replace("-", "_")))
        ]
        if required
        else []
    )
    lower = goal.lower()
    deep = (
        bool(_DEEP_RE.search(goal))
        or len(goal) > 600
        or (artifact == "code" and "package" in lower and ("test" in lower or "tests" in lower))
    )
    level = "deep" if deep else ("standard" if artifact not in {"general", "code"} else "fast")
    action = "run"
    fallback = ""
    reason = "fast path: known task/tools"
    install = [item.as_dict() for item in _RECIPES.get(artifact, [])]
    if missing:
        action = "provision" if install else "block"
        fallback = fallbacks.get(artifact, "")
        reason = (
            f"capability missing for {artifact}: {', '.join(missing)}; "
            "provisioning will run before the executor"
            if install
            else f"capability missing for {artifact}: {', '.join(missing)}"
        )
    elif deep:
        reason = "deep path: larger budget and explicit plan"
    elif level == "standard":
        reason = f"standard path: {artifact} capability check"
    steps = 40 if level == "deep" else (24 if level == "standard" else 12)
    return CapabilityPlan(
        level=level,
        artifact=artifact,
        action=action,
        required=required,
        missing=missing,
        install=install,
        recommended_max_steps=steps,
        fallback=fallback,
        reason=reason,
    )
