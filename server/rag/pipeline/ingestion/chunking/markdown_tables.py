"""Render Markdown table rows while retaining their source coordinates."""

import re


def normalize_source_line(line):
    return " ".join(line.replace("**", "").replace("__", "").replace("*", "").split())


def _split_table_row(line: str) -> list[str]:
    stripped = line.strip()
    cells = re.split(r"(?<!\\)\|", stripped)[1:-1]
    return [
        re.sub(r"\s*<br\s*/?>\s*", "; ", cell, flags=re.IGNORECASE).replace(r"\|", "|").strip()
        for cell in cells
    ]


def linearized_lines(lines):
    """Yield (one-based source line, text) using the ingestion table format."""
    position = 0
    while position < len(lines):
        line = lines[position].strip()
        separator = lines[position + 1].strip() if position + 1 < len(lines) else ""
        if (
            line.startswith("|") and line.endswith("|")
            and separator.startswith("|") and separator.endswith("|")
            and "-" in separator and all(char in " |:-" for char in separator)
        ):
            headers = _split_table_row(line)
            position += 2
            while position < len(lines):
                row = lines[position].strip()
                if not (row.startswith("|") and row.endswith("|")):
                    break
                values = _split_table_row(row)
                sections = []
                for header, cell in zip(headers, values):
                    if cell:
                        value = {"✅ Yes": "Yes", "❌ No": "No"}.get(cell, cell)
                        sections.append(f"{header}: {value}")
                if sections:
                    yield position + 1, ". ".join(sections) + "."
                position += 1
            continue
        yield position + 1, lines[position]
        position += 1
