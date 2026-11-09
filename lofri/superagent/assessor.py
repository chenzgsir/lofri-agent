"""Eval assessors: keyword fallback and optional LLM judgement.

The gate stays deterministic. Only the assessment of admitted/inferred
candidates may use a model; a failure falls back to the keyword matcher so a
provider outage cannot silently accept work.
"""

from __future__ import annotations

import json
import re
from typing import Any, Protocol

from lofri.llm.client import LLMClient


class Assessor(Protocol):
    def assess(self, rules: list[dict[str, Any]], text: str) -> list[str]: ...


class KeywordAssessor:
    """Deterministic matcher used as default and as LLM fallback."""

    def assess(self, rules: list[dict[str, Any]], text: str) -> list[str]:
        haystack = text.lower()
        matched: list[str] = []
        for rule in rules:
            if not isinstance(rule, dict):
                continue
            keywords = rule.get("keywords") or []
            if not isinstance(keywords, list):
                continue
            if any(str(keyword).lower() in haystack for keyword in keywords):
                matched.append(str(rule.get("id") or rule.get("name") or "rule"))
        return matched


_JSON_RE = re.compile(r"\{.*\}", re.DOTALL)


class LLMAssessor:
    """Ask a model which enabled Policy rules match a Trigger."""

    def __init__(
        self,
        llm: LLMClient,
        *,
        fallback: Assessor | None = None,
        max_text_chars: int = 12_000,
    ) -> None:
        self.llm = llm
        self.fallback = fallback or KeywordAssessor()
        self.max_text_chars = max_text_chars
        self.last_error: str | None = None

    def assess(self, rules: list[dict[str, Any]], text: str) -> list[str]:
        if not rules:
            return []
        allowed_ids = [
            str(rule.get("id") or rule.get("name"))
            for rule in rules
            if isinstance(rule, dict)
        ]
        prompt = (
            "You are the Eval assessor for a ticket system. Decide which of the "
            "enabled rules match the trigger text. Rules are strict: only match "
            "when the text clearly asks for that kind of work.\n\n"
            f"Enabled rules (JSON):\n{json.dumps(rules, ensure_ascii=False)}\n\n"
            f"Trigger text:\n{text[: self.max_text_chars]}\n\n"
            'Return JSON only: {"matched_rules": ["<id>", ...]}. '
            "Use an empty array when nothing matches."
        )
        messages = [
            {"role": "system", "content": "Return only valid JSON. No markdown."},
            {"role": "user", "content": prompt},
        ]
        try:
            response = self.llm.chat(messages, [])
            content = str(response.message.get("content") or "")
            match = _JSON_RE.search(content)
            if match is None:
                return self.fallback.assess(rules, text)
            parsed = json.loads(match.group(0))
            matched = parsed.get("matched_rules")
            if not isinstance(matched, list):
                return self.fallback.assess(rules, text)
            # Never let the model invent a rule id outside the enabled set.
            return [str(item) for item in matched if str(item) in allowed_ids]
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            return self.fallback.assess(rules, text)
