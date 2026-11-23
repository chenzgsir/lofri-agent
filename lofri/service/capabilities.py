"""Adaptive capability preflight.

Fast path: known task with available tools -> no extra stage.
Standard path: new artifact type or missing capability -> one bounded check.
Deep path: long/multi-stage task -> larger step budget and explicit plan.
"""

from __future__ import annotations

import importlib.util
import json
import re
from dataclasses import asdict, dataclass, field
from typing import Any

from lofri.config import Settings
from lofri.errors import CapabilityError, ConfigError, NotFoundError
from lofri.events.models import EventType
from lofri.llm.registry import model_price, resolve_config
from lofri.service.project_env import ensure as ensure_project_env
from lofri.service.provisioning import provision
from lofri.service.thread_service import ThreadService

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


def require_enforceable_cost_cap(settings: Settings, budget_usd: float) -> None:
    """A USD cap on an unpriced model protects nothing, so refuse to run under it.

    Unpriced usage is recorded as 0, which left ``--budget-usd`` silently inert
    across 138k tokens. Blocking here is fixable without a restart: register a
    price and the scheduler picks the thread up again.
    """
    if budget_usd <= 0:
        return
    resolved = resolve_config(settings, require_key=False)
    if model_price(resolved.model, settings.home) is None:
        raise ConfigError(
            f"cost budget cannot be enforced: model '{resolved.model}' has no price;"
            f" run `lofri llm pricing {resolved.model} --input X --output Y`"
            " or clear --budget-usd"
        )


def prepare_run(
    service: ThreadService, thread_id: str, *, settings: Settings
) -> CapabilityPlan:
    """Run the preflight and honour its provisioning promise before any executor.

    Shared by the web API and the CLI so both paths gate on the same project
    policy and record the same events.
    """
    thread = service.get_thread(thread_id)
    if thread is None:
        raise NotFoundError(f"thread not found: {thread_id}")
    require_enforceable_cost_cap(settings, float(thread["budget_usd"]))
    try:
        input_value = json.loads(str(thread["input_json"] or "{}"))
    except (TypeError, ValueError):
        input_value = {}
    goal = str(input_value.get("goal") or "") if isinstance(input_value, dict) else ""
    plan = preflight_task(goal)
    service.append_event(
        thread_id,
        EventType.PREFLIGHT,
        actor="supervisor",
        payload={"preflight": plan.as_dict()},
    )
    if plan.install:
        policy = service.get_project_policy(thread_id)
        allowed_provisioning = policy.get("allowed_provisioning")
        if isinstance(allowed_provisioning, list):
            denied = [
                package for package in plan.required if package not in allowed_provisioning
            ]
            if denied:
                raise CapabilityError(
                    "provisioning blocked by project policy: " + ", ".join(denied)
                )
        if not settings.auto_provision:
            raise CapabilityError(
                f"capability preflight blocked: {plan.reason}; "
                f"fallback={plan.fallback or 'none'}"
            )
        try:
            env = ensure_project_env(str(thread["project_name"]), settings.home)
        except Exception as exc:
            raise CapabilityError(f"project env failed: {exc}") from exc
        service.set_thread_env(thread_id, str(env.path))
        install = provision(plan.as_dict(), environment=env)
        service.append_event(
            thread_id,
            EventType.PROVISION,
            actor="supervisor",
            payload={"provision": install.as_dict(), "environment": env.as_dict()},
        )
        if not install.ok:
            raise CapabilityError(
                f"provisioning failed: {install.error}; fallback={plan.fallback or 'none'}"
            )
    if plan.action == "block":
        raise CapabilityError(
            f"capability preflight blocked: {plan.reason}; fallback={plan.fallback or 'none'}"
        )
    return plan
