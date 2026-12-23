"""
Safe Notification Template Renderer and HTML Sanitizer.
Ensures strict placeholder validation, safe dynamic value escaping,
email subject header injection prevention, and HTML sanitization.
"""

from html import escape as escape_attribute
from html import unescape
from html.parser import HTMLParser
import re
from typing import Any
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError
from django.utils.html import escape

from apps.workflow.constants import NotificationContentKeys

from .constants import SUPPORTED_PLACEHOLDERS, get_sample_context

PLACEHOLDER_PATTERN = re.compile(r"\{([a-zA-Z0-9_]+)\}")
WORKFLOW_MARKER_PATTERN = re.compile(r"<p>\[\[([A-Z_]+)\]\]</p>")
WORKFLOW_GREETING = "<p>Dear {student_name},</p>"
WORKFLOW_FOOTER = (
    "<p>Remarks: {remarks}</p>\n"
    "<p>Current status: {new_status}</p>\n"
    "<p>Track your request: <a href=\"{portal_url}\">{portal_url}</a></p>\n"
    "<p>Regards,<br/>Controller of Examinations</p>"
)
WORKFLOW_STATUSES = tuple(NotificationContentKeys.all())

ALLOWED_TAGS = {
    "p", "br", "hr", "strong", "b", "em", "i", "u", "s",
    "ul", "ol", "li", "h1", "h2", "h3", "h4", "h5", "h6",
    "table", "thead", "tbody", "tr", "th", "td",
    "div", "span", "a", "blockquote", "code", "pre", "small",
}

ALLOWED_ATTRIBUTES = {
    "a": {"href", "title", "target", "rel"},
    "th": {"align", "valign", "colspan", "rowspan", "style"},
    "td": {"align", "valign", "colspan", "rowspan", "style"},
    "table": {"border", "cellpadding", "cellspacing", "width", "style", "align"},
    "div": {"style", "class", "align"},
    "span": {"style", "class"},
    "p": {"style", "align"},
}

DISALLOWED_SCHEMES = ("javascript:", "vbscript:", "data:", "file:")


class TemplateTagValidator(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.errors: list[str] = []
        self.stack: list[str] = []
        self.anchor_attributes: list[list[tuple[str, str | None]]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]):
        tag = tag.lower()
        if tag == "a":
            self.anchor_attributes.append(attrs)
        if tag not in {"p", "br", "a"}:
            self.errors.append(f"Tag <{tag}> is not allowed.")
            return
        if tag != "br":
            self.stack.append(tag)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]):
        self.handle_starttag(tag, attrs)
        if tag.lower() != "br" and self.stack:
            self.stack.pop()

    def handle_endtag(self, tag: str):
        tag = tag.lower()
        if tag == "br":
            self.errors.append("The <br> tag cannot have a closing tag.")
        elif not self.stack or self.stack[-1] != tag:
            self.errors.append(f"Unexpected closing tag </{tag}>.")
        else:
            self.stack.pop()


def validate_template_tags(template_body: str) -> None:
    parser = TemplateTagValidator()
    parser.feed(template_body or "")
    parser.close()
    if parser.stack:
        parser.errors.append(f"Unclosed tag <{parser.stack[-1]}>.")
    if parser.errors:
        raise ValidationError(parser.errors)


class HTMLSanitizer(HTMLParser):
    """
    Allowlist-based HTML sanitizer that strips dangerous tags (script, iframe, etc.),
    removes JavaScript pseudo-protocols from attributes, and drops unknown tags/attributes.
    """

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.output: list[str] = []
        self.suppress_content_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]):
        tag_lower = tag.lower()

        # Completely strip content of dangerous container tags
        if tag_lower in {"script", "style", "iframe", "object", "embed", "applet"}:
            self.suppress_content_depth += 1
            return

        if self.suppress_content_depth > 0:
            return

        if tag_lower not in ALLOWED_TAGS:
            return  # skip disallowed tag

        allowed_attr_names = ALLOWED_ATTRIBUTES.get(tag_lower, set())
        clean_attrs: list[str] = []

        for name, value in attrs:
            name_lower = name.lower()
            if name_lower.startswith("on"):
                continue  # strip any event handlers (onclick, onload, etc.)

            if name_lower in allowed_attr_names and value is not None:
                val_stripped = value.strip().lower()
                # Only allow links with safe schemes. Placeholders are rendered
                # before sanitization so a token cannot bypass this check.
                if name_lower == "href":
                    if any(scheme in val_stripped for scheme in DISALLOWED_SCHEMES):
                        continue
                    scheme = urlsplit(val_stripped).scheme
                    if scheme and scheme not in {"http", "https", "mailto"}:
                        continue
                    # Force safe rel for links with target
                    if not any(a[0].lower() == "rel" for a in attrs):
                        clean_attrs.append('rel="noopener noreferrer"')

                # Basic inline style sanitization: prevent expression(), behavior, etc.
                if name_lower == "style":
                    if "expression" in val_stripped or "javascript:" in val_stripped or "url(" in val_stripped:
                        continue

                clean_attrs.append(
                    f'{name_lower}="{escape_attribute(value, quote=True)}"'
                )

        attr_str = f" {' '.join(clean_attrs)}" if clean_attrs else ""
        if tag_lower in {"br", "hr"}:
            self.output.append(f"<{tag_lower}{attr_str} />")
        else:
            self.output.append(f"<{tag_lower}{attr_str}>")

    def handle_endtag(self, tag: str):
        tag_lower = tag.lower()
        if tag_lower in {"script", "style", "iframe", "object", "embed", "applet"}:
            if self.suppress_content_depth > 0:
                self.suppress_content_depth -= 1
            return

        if self.suppress_content_depth > 0:
            return

        if tag_lower in ALLOWED_TAGS and tag_lower not in {"br", "hr"}:
            self.output.append(f"</{tag_lower}>")

    def handle_data(self, data: str):
        if self.suppress_content_depth == 0:
            self.output.append(escape(data))

    def handle_entityref(self, name: str):
        if self.suppress_content_depth == 0:
            self.output.append(f"&{name};")

    def handle_charref(self, name: str):
        if self.suppress_content_depth == 0:
            self.output.append(f"&#{name};")

    def get_clean_html(self) -> str:
        return "".join(self.output)


def sanitize_html(raw_html: str) -> str:
    """Sanitize arbitrary admin-authored HTML against allowlist."""
    if not raw_html:
        return ""
    sanitizer = HTMLSanitizer()
    sanitizer.feed(raw_html)
    sanitizer.close()
    return sanitizer.get_clean_html()


def html_to_plain_text(html_text: str) -> str:
    """Convert HTML content into clean, readable plain text."""
    if not html_text:
        return ""
    # Keep paragraph blocks distinct in the plain-text alternative.
    text = re.sub(
        r"<(?:br|hr)[^>]*>",
        "\n",
        html_text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        r"</(?:p|tr|h[1-6]|li)\s*>",
        "\n\n",
        text,
        flags=re.IGNORECASE,
    )
    # Strip remaining HTML tags
    text = re.sub(r"<[^>]+>", "", text)
    # Decode HTML entities (&nbsp;, &amp;, etc.)
    text = unescape(text)
    # Collapse excess empty lines
    lines = [line.strip() for line in text.splitlines()]
    text = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def extract_placeholders(text: str) -> set[str]:
    """Find all placeholder keys `{key}` in the provided text."""
    if not text:
        return set()
    return set(PLACEHOLDER_PATTERN.findall(text))


def validate_placeholders(text: str, field_name: str = "template") -> None:
    """
    Ensure all placeholder tokens in `text` belong to SUPPORTED_PLACEHOLDERS.
    Raises ValidationError with a descriptive message if invalid tokens are found.
    """
    placeholders = extract_placeholders(text)
    allowed = set(SUPPORTED_PLACEHOLDERS.keys())
    unknown = placeholders - allowed
    if unknown:
        unknown_list = ", ".join(f"{{{k}}}" for k in sorted(unknown))
        allowed_list = ", ".join(f"{{{k}}}" for k in sorted(allowed))
        raise ValidationError(
            f"Invalid placeholders found in {field_name}: {unknown_list}. "
            f"Allowed placeholders are: {allowed_list}"
        )


def validate_subject(subject: str) -> None:
    """Validate email subject to prevent header injection attacks and empty subjects."""
    if not subject or not subject.strip():
        raise ValidationError("Subject cannot be empty.")
    if "\r" in subject or "\n" in subject:
        raise ValidationError("Subject cannot contain newline characters (CRLF injection prevention).")
    validate_placeholders(subject, field_name="subject")


def validate_template_content(subject: str, template_body: str) -> None:
    """Comprehensive validation of template subject and body."""
    validate_subject(subject)
    if not template_body or not template_body.strip():
        raise ValidationError("Template body cannot be empty.")
    validate_placeholders(template_body, field_name="template_body")
    validate_template_tags(template_body)


def _nonempty_template_text(value: str) -> bool:
    text = re.sub(r"<br\s*/?>", "", value, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]*>", "", text)
    text = PLACEHOLDER_PATTERN.sub("placeholder", text)
    return bool(unescape(text).strip())


def parse_workflow_sections(
    template_body: str,
    *,
    require_all: bool = True,
) -> dict[str, dict[str, str]]:
    """Extract status sections from the fixed workflow email layout."""
    body = (template_body or "").strip()
    if not body.startswith(WORKFLOW_GREETING) or not body.endswith(WORKFLOW_FOOTER):
        raise ValidationError("Workflow greeting and footer must remain unchanged.")

    raw_markers = re.findall(r"\[\[.*?\]\]", body)
    marker_matches = list(WORKFLOW_MARKER_PATTERN.finditer(body))
    if len(raw_markers) != len(marker_matches):
        raise ValidationError("Each workflow status marker must be in its own paragraph.")

    found_statuses = [match.group(1) for match in marker_matches]
    duplicates = sorted(
        status for status in set(found_statuses) if found_statuses.count(status) > 1
    )
    unknown = sorted(set(found_statuses) - set(WORKFLOW_STATUSES))
    if duplicates:
        raise ValidationError(
            f"Workflow status sections are duplicated: {', '.join(duplicates)}."
        )
    if unknown:
        raise ValidationError(
            f"Unsupported workflow status markers: {', '.join(unknown)}."
        )
    if require_all:
        missing = [status for status in WORKFLOW_STATUSES if status not in found_statuses]
        if missing:
            raise ValidationError(
                f"Workflow status sections are missing: {', '.join(missing)}."
            )

    sections: dict[str, dict[str, str]] = {}
    for index, marker in enumerate(marker_matches):
        end = (
            marker_matches[index + 1].start()
            if index + 1 < len(marker_matches)
            else len(body) - len(WORKFLOW_FOOTER)
        )
        section_text = body[marker.end() : end]
        parsed = re.fullmatch(
            r"\s*<p>Subject:\s*(.*?)</p>\s*((?:<p>.*?</p>\s*)+)",
            section_text,
            flags=re.DOTALL,
        )
        if parsed is None:
            raise ValidationError(
                f"The {marker.group(1)} section must contain a subject and message."
            )

        subject = parsed.group(1).strip()
        content = parsed.group(2).strip()
        validate_subject(subject)
        if len(subject) > 200:
            raise ValidationError(
                f"The {marker.group(1)} section subject cannot exceed 200 characters."
            )
        if not any(
            _nonempty_template_text(paragraph)
            for paragraph in re.findall(r"<p>(.*?)</p>", content, flags=re.DOTALL)
        ):
            raise ValidationError(
                f"The {marker.group(1)} section message cannot be empty."
            )
        sections[marker.group(1)] = {"subject": subject, "content": content}

    return sections


def validate_workflow_template(template_body: str) -> None:
    parser = TemplateTagValidator()
    parser.feed(template_body or "")
    parser.close()
    if parser.stack:
        parser.errors.append(f"Unclosed tag <{parser.stack[-1]}>.")
    if parser.errors:
        raise ValidationError(parser.errors)
    for attrs in parser.anchor_attributes:
        if len(attrs) != 1 or attrs[0][0].lower() != "href":
            raise ValidationError(
                "Workflow links may only have an href attribute."
            )
        if attrs[0][1] != "{portal_url}":
            raise ValidationError("Workflow link href must be {portal_url}.")
    required = {"student_name", "new_status", "portal_url"}
    missing = required - extract_placeholders(template_body)
    if missing:
        raise ValidationError(
            "Workflow body is missing required placeholders: "
            + ", ".join(f"{{{name}}}" for name in sorted(missing))
            + "."
        )
    parse_workflow_sections(template_body)


def extract_workflow_section(
    template_body: str,
    status: str,
    *,
    require_all: bool = False,
) -> dict[str, str] | None:
    sections = parse_workflow_sections(template_body, require_all=require_all)
    return sections.get(status)


def _normalize_status(status: str) -> str:
    return str(status or "").strip().upper().replace(" ", "_")


def _plain_and_html_contexts(context: dict[str, Any] | None):
    ctx = context or {}
    plain_ctx: dict[str, str] = {}
    html_ctx: dict[str, str] = {}
    for key in SUPPORTED_PLACEHOLDERS:
        val = ctx.get(key)
        val_str = "" if val is None else str(val)
        if key in {"new_status", "previous_status"} and re.fullmatch(
            r"[A-Z][A-Z0-9_]*", val_str
        ):
            val_str = " ".join(part.capitalize() for part in val_str.split("_"))
        plain_ctx[key] = val_str
        html_ctx[key] = escape(val_str)
    return plain_ctx, html_ctx


OPTIONAL_PARAGRAPH_PLACEHOLDERS = {"previous_status", "document_name", "remarks"}


def _remove_empty_optional_paragraphs(
    body_template: str,
    plain_context: dict[str, str],
) -> str:
    def remove_if_empty(match: re.Match) -> str:
        optional_keys = extract_placeholders(match.group(0)) & OPTIONAL_PARAGRAPH_PLACEHOLDERS
        if any(not plain_context.get(key, "").strip() for key in optional_keys):
            return ""
        return match.group(0)

    return re.sub(
        r"<p\b[^>]*>.*?</p\s*>",
        remove_if_empty,
        body_template,
        flags=re.IGNORECASE | re.DOTALL,
    )


def render_email(
    subject_template: str,
    body_template: str,
    context: dict[str, Any] | None = None,
    sanitize: bool = True,
) -> tuple[str, str, str]:
    """
    Render subject and body placeholders, sanitize the final HTML once, and
    derive the plain-text alternative from that same rendered body.
    Returns: (rendered_subject, rendered_html, rendered_text)
    """
    validate_template_content(subject_template, body_template)
    plain_ctx, html_ctx = _plain_and_html_contexts(context)

    rendered_subject = PLACEHOLDER_PATTERN.sub(
        lambda m: plain_ctx.get(m.group(1), ""), unescape(subject_template)
    ).strip()
    rendered_subject = re.sub(r"[\r\n]+", " ", rendered_subject).strip()

    body_with_optional_lines = _remove_empty_optional_paragraphs(body_template, plain_ctx)
    rendered_html = PLACEHOLDER_PATTERN.sub(
        lambda match: html_ctx.get(match.group(1), ""),
        body_with_optional_lines,
    )
    if sanitize:
        rendered_html = sanitize_html(rendered_html)

    rendered_text = html_to_plain_text(rendered_html)
    return rendered_subject, rendered_html, rendered_text


def preview_template(
    subject_template: str,
    body_template: str,
    custom_context: dict[str, Any] | None = None,
    workflow: bool = False,
    is_sample: bool = True,
) -> dict[str, str]:
    """Preview a template with sample context and optional placeholder overrides."""
    merged_ctx = get_sample_context()
    if custom_context:
        merged_ctx.update({k: str(v) for k, v in custom_context.items() if v is not None})
    if workflow or "[[" in (body_template or ""):
        status_value = merged_ctx.get("new_status", "")
        if not status_value.strip():
            raise ValidationError("Preview workflow status cannot be empty.")
        status = _normalize_status(status_value)
        section = extract_workflow_section(
            body_template, status, require_all=True
        )
        if section is None:
            raise ValidationError(f"No workflow section exists for {status}.")
        body_template = (
            f"{WORKFLOW_GREETING}\n{section['content']}\n{WORKFLOW_FOOTER}"
        )
        subject_template = section["subject"]

    subj, html_body, text_body = render_email(
        subject_template=subject_template,
        body_template=body_template,
        context=merged_ctx,
        sanitize=True,
    )
    if is_sample:
        sample_note = "Sample data preview - not a real request."
        subj = f"[SAMPLE] {subj}"
        html_body = f'<p><em>{sample_note}</em></p>\n{html_body}'
        text_body = f"{sample_note}\n\n{text_body}"
    return {
        "subject": subj,
        "html": html_body,
        "text": text_body,
        "is_sample": is_sample,
    }
