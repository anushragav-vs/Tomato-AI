"""Security & guardrails middleware: PII redaction, blocked topics, JSON-schema validation.

NOTE / LIMITATION:
Regex-based PII redaction is deterministic and fast on the gateway hot path,
but cannot guarantee 100% detection of every obfuscated, contextual, or
transliterated personal identifier. For regulated workloads, pair this layer
with a dedicated NER/DLP service.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from jsonschema import ValidationError, validate

from backend.config import get_settings

# Order matters: more specific patterns run first so digits aren't partially consumed.
_PII_PATTERNS: List[Tuple[str, re.Pattern[str], str]] = [
    ("EMAIL", re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"), "[EMAIL_REDACTED]"),
    ("PAN", re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b"), "[PAN_REDACTED]"),
    ("AADHAAR", re.compile(r"\b[2-9][0-9]{3}[\s\-]?[0-9]{4}[\s\-]?[0-9]{4}\b"), "[AADHAAR_REDACTED]"),
    (
        "PHONE",
        re.compile(r"(?:\+91[\s\-]?|(?<![\w]))[6-9][0-9]{4}[\s\-]?[0-9]{5}\b"),
        "[PHONE_REDACTED]",
    ),
    (
        "PHONE",
        re.compile(r"\+[1-9][0-9]{0,2}[\s\-]?[0-9]{2,4}[\s\-]?[0-9]{3,4}[\s\-]?[0-9]{3,4}\b"),
        "[PHONE_REDACTED]",
    ),
]

# Hindi-language context markers (bonus feature) to detect phone/ID mentions adjacent to Devanagari labels.
_HINDI_PII_PATTERNS: List[Tuple[str, re.Pattern[str], str]] = [
    (
        "PHONE",
        re.compile(r"((?:फ़ोन|फोन|मोबाइल|संपर्क)\s*(?:नंबर|नं\.?)?\s*[:\-]?\s*)([0-9\s\-]{8,14})"),
        r"\1[PHONE_REDACTED]",
    ),
    (
        "AADHAAR",
        re.compile(r"(आधार\s*(?:नंबर|संख्या)?\s*[:\-]?\s*)([0-9\s\-]{12,16})"),
        r"\1[AADHAAR_REDACTED]",
    ),
    (
        "PAN",
        re.compile(r"(पैन\s*(?:नंबर|कार्ड)?\s*[:\-]?\s*)([A-Za-z0-9]{10})"),
        r"\1[PAN_REDACTED]",
    ),
]


@dataclass
class RedactionResult:
    text: str
    redacted: bool = False
    entity_types: List[str] = field(default_factory=list)


def redact_text(text: str) -> RedactionResult:
    """Detect and redact PII patterns from text."""
    if not text:
        return RedactionResult(text=text)
    updated = text
    found: List[str] = []

    if get_settings().guardrails_enable_hindi_pii:
        for label, pattern, replacement in _HINDI_PII_PATTERNS:
            new_text, count = pattern.subn(replacement, updated)
            if count > 0:
                updated = new_text
                if label not in found:
                    found.append(label)

    for label, pattern, replacement in _PII_PATTERNS:
        new_text, count = pattern.subn(replacement, updated)
        if count > 0:
            updated = new_text
            if label not in found:
                found.append(label)

    return RedactionResult(text=updated, redacted=bool(found), entity_types=found)


def redact_messages(messages: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], bool, List[str]]:
    """Return a deep-copied list of messages with PII redacted from string contents."""
    cleaned: List[Dict[str, Any]] = []
    any_redacted = False
    entities: List[str] = []

    for msg in messages:
        copy = dict(msg)
        content = copy.get("content")
        if isinstance(content, str):
            res = redact_text(content)
            copy["content"] = res.text
            if res.redacted:
                any_redacted = True
                for et in res.entity_types:
                    if et not in entities:
                        entities.append(et)
        cleaned.append(copy)

    return cleaned, any_redacted, entities


def check_blocked_topics(messages: List[Dict[str, Any]], blocked_topics: List[str]) -> Optional[str]:
    """Check user/system messages against team's blocked-topic policy."""
    if not blocked_topics:
        return None
    combined_parts: List[str] = []
    for m in messages:
        if m.get("role") in ("user", "system") and isinstance(m.get("content"), str):
            combined_parts.append(m["content"].lower())
    haystack = " ".join(combined_parts)

    for topic in blocked_topics:
        t = (topic or "").strip().lower()
        if not t:
            continue
        pattern = re.compile(rf"\b{re.escape(t)}\b", re.IGNORECASE)
        if pattern.search(haystack):
            return topic
    return None


def extract_json_schema(response_format: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Extract JSON Schema dict from OpenAI-style response_format."""
    if not response_format or not isinstance(response_format, dict):
        return None
    fmt_type = response_format.get("type")
    if fmt_type == "json_schema":
        js = response_format.get("json_schema") or {}
        if isinstance(js, dict) and "schema" in js:
            return js["schema"]
        if isinstance(js, dict) and "properties" in js:
            return js
    return None


def validate_json_output(content: Optional[str], schema: Dict[str, Any]) -> Tuple[bool, Optional[str], Optional[Any]]:
    """Validate model string output against a JSON Schema. Returns (valid, error_message, parsed_json)."""
    if not content:
        return False, "Empty response content; expected JSON object.", None
    cleaned = content.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        return False, f"Invalid JSON: {exc.msg}", None

    try:
        validate(instance=parsed, schema=schema)
        return True, None, parsed
    except ValidationError as exc:
        return False, f"JSON Schema validation failed: {exc.message}", parsed
