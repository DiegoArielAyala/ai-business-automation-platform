"""Server-rendered SVG visualization of a workflow definition (phase 6).

The canvas is read-only: it draws the exact definition stored in an immutable
``WorkflowVersion`` so operators can see the flow (steps, types, details and
``when`` conditions) without reading raw JSON. Rendering is a pure function of
the stored dict — no database, no request context, no JavaScript.

Security: every string that comes from user input (step names, prompts, URLs,
condition paths/values) is HTML-escaped before it reaches the markup, and the
output is a single ``<svg>`` root with no scripts or event handlers. This is
what makes it safe to hand the result to the template as trusted markup.
"""

from html import escape
from urllib.parse import urlsplit

NODE_WIDTH = 320
NODE_GAP = 64  # vertical room for the connector between two nodes
PADDING = 24

TITLE_MAX_CHARS = 44
DETAIL_MAX_CHARS = 46
DETAIL_MAX_LINES = 3
CONDITION_MAX_CHARS = 52
CONDITION_MAX_LINES = 5

LINE_HEIGHT_TITLE = 20
LINE_HEIGHT_DETAIL = 16
LINE_HEIGHT_CONDITION = 15

# Colors are inline attributes: the SVG is not scanned by Tailwind, so the
# graph must not depend on classes that only exist in the compiled CSS.
STEP_STYLES = {
    "ai": {"stroke": "#4f46e5", "tint": "#eef2ff", "label": "AI"},
    "http": {"stroke": "#0284c7", "tint": "#e0f2fe", "label": "HTTP"},
    "slack": {"stroke": "#059669", "tint": "#d1fae5", "label": "SLACK"},
    "retrieve": {"stroke": "#7c3aed", "tint": "#f5f3ff", "label": "RETRIEVE"},
}
DEFAULT_STYLE = {"stroke": "#64748b", "tint": "#f1f5f9", "label": "STEP"}

CONDITION_COLOR = "#b45309"
TEXT_PRIMARY = "#0f172a"
TEXT_MUTED = "#475569"


def _fit(text: str, max_chars: int) -> str:
    """Truncate to ``max_chars`` with an ellipsis; never raises."""
    text = str(text).replace("\n", " ").strip()
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 1].rstrip() + "…"


def _wrap(text: str, max_chars: int, max_lines: int) -> list[str]:
    """Greedy word wrap that also breaks over-long words (e.g. URLs).

    Returns at most ``max_lines`` lines; the last line is ellipsized when
    content was dropped.
    """
    words = _fit(text, max_chars * max_lines * 2).split()
    lines: list[str] = []
    current = ""
    truncated = False

    for word in words:
        # A single word longer than a line is hard-split so it stays visible.
        while len(word) > max_chars:
            if current:
                lines.append(current)
                current = ""
            lines.append(word[: max_chars - 1] + "…")
            word = word[max_chars - 1 :]
            truncated = True
            if len(lines) >= max_lines:
                return lines[:max_lines]
        candidate = f"{current} {word}".strip()
        if len(candidate) <= max_chars:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word
            if len(lines) >= max_lines:
                return lines[:max_lines]
        if len(lines) >= max_lines:
            return lines[:max_lines]

    if current:
        if len(lines) < max_lines:
            lines.append(current)
        else:
            truncated = True

    if truncated and lines:
        lines[-1] = _fit(lines[-1] + "…", max_chars + 1)
    return lines[:max_lines]


def _step_detail(step: dict) -> str:
    """One-line human summary of what the step does."""
    step_type = step.get("type")
    if step_type == "ai":
        return step.get("prompt") or ""
    if step_type == "http":
        url = str(step.get("url") or "")
        try:
            parts = urlsplit(url)
            target = parts.netloc + (parts.path if parts.path not in ("", "/") else "")
        except ValueError:
            target = url
        return f"{step.get('method', 'POST')} {target}".strip()
    if step_type == "slack":
        return step.get("message_template") or ""
    if step_type == "retrieve":
        return step.get("query_template") or "search all documents"
    return ""


def _condition_text(condition: dict) -> str:
    if not isinstance(condition, dict):
        return ""
    path = condition.get("path", "")
    op = condition.get("op", "")
    value = condition.get("value")
    if value is None:
        return f"{path} {op}".strip()
    if isinstance(value, list):
        rendered = ", ".join(str(item) for item in value)
    else:
        rendered = str(value)
    return f"{path} {op} {rendered}".strip()


def _node_lines(step: dict) -> dict:
    """Pre-compute the wrapped text lines and the resulting node height."""
    conditions = step.get("when") or []
    if not isinstance(conditions, list):
        conditions = []

    title_lines = _wrap(step.get("name") or "Untitled step", TITLE_MAX_CHARS, 2)
    detail_lines = _wrap(_step_detail(step), DETAIL_MAX_CHARS, DETAIL_MAX_LINES)
    condition_lines = [
        _fit(_condition_text(condition), CONDITION_MAX_CHARS)
        for condition in conditions[:CONDITION_MAX_LINES]
    ]

    height = 16  # top padding
    height += len(title_lines) * LINE_HEIGHT_TITLE
    height += 6 + 14  # type label line
    if detail_lines:
        height += 6 + len(detail_lines) * LINE_HEIGHT_DETAIL
    if condition_lines:
        height += 10 + 12 + len(condition_lines) * LINE_HEIGHT_CONDITION
    height += 14  # bottom padding

    return {
        "title": title_lines,
        "detail": detail_lines,
        "conditions": condition_lines,
        "height": max(height, 96),
        "has_conditions": bool(condition_lines),
    }


def render_workflow_canvas(definition) -> str:
    """Return a self-contained ``<svg>`` string for ``definition``.

    Accepts the raw stored dict. Fields are read defensively with ``.get`` so a
    malformed row renders an empty/partial graph instead of raising a 500 —
    published definitions are validated, but the canvas must never be the thing
    that breaks a page.
    """
    steps = definition.get("steps") if isinstance(definition, dict) else None
    if not isinstance(steps, list):
        steps = []
    steps = [step if isinstance(step, dict) else {} for step in steps]

    nodes = [_node_lines(step) for step in steps]
    width = PADDING * 2 + NODE_WIDTH
    height = PADDING * 2 + sum(node["height"] for node in nodes)
    height += NODE_GAP * max(len(nodes) - 1, 0)

    style = STEP_STYLES.get
    parts: list[str] = []
    parts.append(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="Workflow definition with {len(nodes)} steps">'
    )
    parts.append("<title>Workflow definition</title>")
    parts.append(
        '<defs><marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" '
        'markerWidth="6" markerHeight="6" orient="auto-start-reverse">'
        '<path d="M 0 0 L 10 5 L 0 10 z" fill="#94a3b8"/></marker></defs>'
    )

    x = PADDING
    center = x + NODE_WIDTH / 2
    y = PADDING
    previous_bottom = None

    for index, (step, node) in enumerate(zip(steps, nodes, strict=True)):
        step_type = step.get("type")
        step_style = style(step_type, DEFAULT_STYLE)

        if previous_bottom is not None:
            # Dashed connector into a conditional step: it only runs when true.
            dashed = ' stroke-dasharray="6 5"' if node["has_conditions"] else ""
            stroke = CONDITION_COLOR if node["has_conditions"] else "#94a3b8"
            parts.append(
                f'<line x1="{center}" y1="{previous_bottom}" x2="{center}" y2="{y}" '
                f'stroke="{stroke}" stroke-width="2"{dashed} marker-end="url(#arrow)"/>'
            )
            if node["has_conditions"]:
                mid = (previous_bottom + y) / 2
                parts.append(
                    f'<text x="{center + 12}" y="{mid + 4}" font-size="11" '
                    f'fill="{CONDITION_COLOR}">runs only if true</text>'
                )

        node_height = node["height"]
        parts.append(
            f'<g data-step="{index}" data-step-type="{escape(str(step_type or "unknown"))}">'
        )
        parts.append(
            f'<rect x="{x}" y="{y}" width="{NODE_WIDTH}" height="{node_height}" rx="12" '
            f'fill="{step_style["tint"]}" stroke="{step_style["stroke"]}" stroke-width="1.5"/>'
        )

        cursor = y + 16
        parts.append(
            f'<text x="{x + 16}" y="{cursor}" font-size="11" font-weight="700" '
            f'letter-spacing="1.2" fill="{step_style["stroke"]}">'
            f"{escape(step_style['label'])}</text>"
        )
        cursor += 6 + 14

        for line in node["title"]:
            cursor += LINE_HEIGHT_TITLE
            parts.append(
                f'<text x="{x + 16}" y="{cursor}" font-size="15" font-weight="600" '
                f'fill="{TEXT_PRIMARY}">{escape(line)}</text>'
            )

        if node["detail"]:
            cursor += 6
            for line in node["detail"]:
                cursor += LINE_HEIGHT_DETAIL
                parts.append(
                    f'<text x="{x + 16}" y="{cursor}" font-size="12" fill="{TEXT_MUTED}">'
                    f"{escape(line)}</text>"
                )

        if node["conditions"]:
            cursor += 10
            parts.append(
                f'<text x="{x + 16}" y="{cursor + 12}" font-size="10" font-weight="700" '
                f'letter-spacing="1" fill="{CONDITION_COLOR}">CONDITION</text>'
            )
            cursor += 12
            for line in node["conditions"]:
                cursor += LINE_HEIGHT_CONDITION
                parts.append(
                    f'<text x="{x + 16}" y="{cursor}" font-size="11" '
                    f'font-family="ui-monospace, monospace" fill="{CONDITION_COLOR}">'
                    f"when {escape(line)}</text>"
                )

        parts.append("</g>")

        previous_bottom = y + node_height
        y = previous_bottom + NODE_GAP

    parts.append("</svg>")
    return "".join(parts)
