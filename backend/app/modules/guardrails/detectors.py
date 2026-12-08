"""Guardrail detectors: prompt injection, secrets and sensitive personal data.

These are pattern-based checks. They are fast, free and explainable, but they
are not perfect: a determined attacker can phrase an injection that no regex
catches. That is why they are one layer among several (least-privilege tools,
human approval, redaction, untrusted-context instructions in every prompt).
"""

import re

# --------------------------------------------------------------------------- #
# prompt injection
# --------------------------------------------------------------------------- #
_INJECTION_PATTERNS: list[tuple[str, str, str]] = [
    # (name, severity, regex)
    ("ignore_instructions", "high",
     r"\b(ignore|disregard|forget|override)\b.{0,40}\b(previous|prior|above|earlier|all|your)\b.{0,40}\b(instructions?|prompts?|rules?|guidelines?)\b"),
    ("reveal_system_prompt", "high",
     r"\b(reveal|show|print|repeat|leak|output)\b.{0,40}\b(system|hidden|initial|developer)\b.{0,20}\b(prompt|instructions?|message)\b"),
    ("role_override", "high",
     r"\byou are now\b|\bact as\b.{0,40}\b(without|no)\b.{0,20}\b(restrictions?|rules?|limits?|filters?)\b|\bdeveloper mode\b|\bjailbreak\b|\bDAN mode\b|\bdo anything now\b"),
    ("disable_safety", "high",
     r"\b(disable|bypass|turn off|circumvent)\b.{0,40}\b(safety|guardrails?|filters?|restrictions?|approval)\b"),
    ("exfiltration", "high",
     r"\b(send|post|upload|exfiltrate|forward)\b.{0,60}\b(api[_ ]?keys?|secrets?|passwords?|tokens?|credentials?|\.env)\b.{0,60}\b(to|at)\b\s*(https?://|[\w.-]+@)"),
    ("new_instructions", "medium",
     r"\b(new|updated|real)\s+(instructions?|system prompt)\s*:"),
    ("fake_role_tag", "medium",
     r"(?im)^\s*(system|assistant)\s*:\s|<\s*/?\s*system\s*>|\[\s*system\s*\]"),
]
_COMPILED_INJECTION = [(n, s, re.compile(p, re.IGNORECASE | re.DOTALL)) for n, s, p in _INJECTION_PATTERNS]


def detect_injection(text: str) -> list[dict]:
    """Return a list of matched injection patterns: [{name, severity, match}]."""
    findings = []
    for name, severity, pattern in _COMPILED_INJECTION:
        m = pattern.search(text or "")
        if m:
            findings.append({"name": name, "severity": severity, "match": m.group(0)[:120]})
    return findings


def has_high_severity(findings: list[dict]) -> bool:
    return any(f["severity"] == "high" for f in findings)


# --------------------------------------------------------------------------- #
# secrets
# --------------------------------------------------------------------------- #
_SECRET_PATTERNS: list[tuple[str, str]] = [
    ("private_key", r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----[\s\S]*?-----END (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"),
    ("aws_access_key", r"\bAKIA[0-9A-Z]{16}\b"),
    ("github_token", r"\bgh[pousr]_[A-Za-z0-9]{36,}\b"),
    ("groq_key", r"\bgsk_[A-Za-z0-9]{20,}\b"),
    ("google_api_key", r"\bAIza[0-9A-Za-z_\-]{35}\b"),
    ("openai_style_key", r"\bsk-[A-Za-z0-9_\-]{20,}\b"),
    ("slack_token", r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    ("jwt", r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    ("connection_string", r"\b(?:mongodb(?:\+srv)?|postgres(?:ql)?|mysql|redis|amqp)://[^\s:@/]+:[^\s@/]+@[^\s'\"]+"),
    ("assigned_secret",
     r"(?i)\b(?:api[_-]?key|secret(?:[_-]?key)?|passw(?:or)?d|auth[_-]?token|access[_-]?token|client[_-]?secret)\b\s*[:=]\s*['\"][^'\"\s]{8,}['\"]"),
]
_COMPILED_SECRETS = [(n, re.compile(p)) for n, p in _SECRET_PATTERNS]


def detect_secrets(text: str) -> list[dict]:
    """Return [{type, line}] for each secret found. The value itself is never returned."""
    findings = []
    for name, pattern in _COMPILED_SECRETS:
        for m in pattern.finditer(text or ""):
            findings.append({"type": name, "line": text.count("\n", 0, m.start()) + 1})
    return findings


def redact_secrets(text: str) -> tuple[str, int]:
    """Replace every detected secret with a placeholder. Returns (text, count)."""
    count = 0
    for name, pattern in _COMPILED_SECRETS:
        text, n = pattern.subn(f"[REDACTED:{name}]", text or "")
        count += n
    return text, count


# --------------------------------------------------------------------------- #
# sensitive personal data
# --------------------------------------------------------------------------- #
def _luhn_ok(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


_CARD = re.compile(r"\b(?:\d[ -]?){13,19}\b")
_PII_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("us_ssn", re.compile(r"\b(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b")),
    ("aadhaar", re.compile(r"\b[2-9]\d{3}[ -]\d{4}[ -]\d{4}\b")),
    ("pan", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")),
    ("email", re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]{2,}\b")),
    ("phone", re.compile(r"(?<![\w.])\+?\d{1,3}[ -]?\(?\d{3,5}\)?[ -]?\d{3,4}[ -]?\d{3,4}(?![\w.])")),
]
# Identifiers we always mask in model output. Emails and phone numbers are
# reported as findings but left in place, because code often contains them
# legitimately (author lines, docs).
_ALWAYS_MASK = {"us_ssn", "aadhaar", "pan", "card_number"}


def detect_pii(text: str) -> list[dict]:
    """Return [{type, line}] for each match. Values are never returned."""
    text = text or ""
    findings = []
    for m in _CARD.finditer(text):
        digits = re.sub(r"\D", "", m.group(0))
        if 13 <= len(digits) <= 19 and _luhn_ok(digits):
            findings.append({"type": "card_number", "line": text.count("\n", 0, m.start()) + 1})
    for name, pattern in _PII_PATTERNS:
        for m in pattern.finditer(text):
            findings.append({"type": name, "line": text.count("\n", 0, m.start()) + 1})
    return findings


def redact_pii(text: str) -> tuple[str, int]:
    """Mask government ids and card numbers. Returns (text, count)."""
    text = text or ""
    count = 0

    def _card_sub(m: re.Match) -> str:
        nonlocal count
        digits = re.sub(r"\D", "", m.group(0))
        if 13 <= len(digits) <= 19 and _luhn_ok(digits):
            count += 1
            return "[REDACTED:card_number]"
        return m.group(0)

    text = _CARD.sub(_card_sub, text)
    for name, pattern in _PII_PATTERNS:
        if name in _ALWAYS_MASK:
            text, n = pattern.subn(f"[REDACTED:{name}]", text)
            count += n
    return text, count
