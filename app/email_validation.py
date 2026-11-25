from __future__ import annotations

from dataclasses import dataclass
import re


COMMON_EMAIL_DOMAIN_TYPOS = {
    "gamil.com": "gmail.com",
    "gmial.com": "gmail.com",
    "hotnail.com": "hotmail.com",
    "outllok.com": "outlook.com",
    "icloud.con": "icloud.com",
    "qq.con": "qq.com",
    "163.con": "163.com",
}

EMAIL_LOCAL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+$")
DOMAIN_LABEL_RE = re.compile(r"^[a-z0-9-]{1,63}$")


@dataclass(slots=True)
class EmailValidationResult:
    normalized_email: str
    domain: str
    suggestion: str | None = None


class EmailValidationError(ValueError):
    def __init__(self, code: str, message: str, suggestion: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.suggestion = suggestion


def validate_email_address(raw_email: str) -> EmailValidationResult:
    if raw_email is None:
        raise EmailValidationError("EMAIL_REQUIRED", "请输入邮箱地址")
    normalized = raw_email.strip().lower()
    if not normalized:
        raise EmailValidationError("EMAIL_REQUIRED", "请输入邮箱地址")
    if len(normalized) > 254:
        raise EmailValidationError("EMAIL_INVALID_FORMAT", "邮箱格式不正确")
    if normalized.count("@") != 1:
        raise EmailValidationError("EMAIL_INVALID_FORMAT", "邮箱格式不正确")
    local_part, domain = normalized.split("@", 1)
    if not local_part or not domain:
        raise EmailValidationError("EMAIL_INVALID_FORMAT", "邮箱格式不正确")
    if len(local_part) > 64 or not EMAIL_LOCAL_RE.fullmatch(local_part):
        raise EmailValidationError("EMAIL_INVALID_FORMAT", "邮箱格式不正确")
    if ".." in normalized:
        raise EmailValidationError("EMAIL_INVALID_FORMAT", "邮箱格式不正确")
    if domain in COMMON_EMAIL_DOMAIN_TYPOS:
        suggestion = COMMON_EMAIL_DOMAIN_TYPOS[domain]
        raise EmailValidationError(
            "EMAIL_DOMAIN_TYPO",
            f"邮箱域名可能有误，你是不是想输入 {suggestion}",
            suggestion=suggestion,
        )
    if "." not in domain:
        raise EmailValidationError("EMAIL_INVALID_DOMAIN", "邮箱域名不正确")
    labels = domain.split(".")
    if any(not label for label in labels):
        raise EmailValidationError("EMAIL_INVALID_DOMAIN", "邮箱域名不正确")
    for label in labels:
        if label.startswith("-") or label.endswith("-") or label.startswith(".") or label.endswith("."):
            raise EmailValidationError("EMAIL_INVALID_DOMAIN", "邮箱域名不正确")
        if not DOMAIN_LABEL_RE.fullmatch(label):
            raise EmailValidationError("EMAIL_INVALID_DOMAIN", "邮箱域名不正确")
    top_level = labels[-1]
    if len(top_level) < 2 or not top_level.isalpha():
        raise EmailValidationError("EMAIL_INVALID_DOMAIN", "邮箱域名不正确")
    return EmailValidationResult(normalized_email=normalized, domain=domain)
