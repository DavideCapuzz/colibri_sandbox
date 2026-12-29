"""What coli chat's modules share."""

RESULT_CHARS = 4000       # one tool result


class ToolError(Exception):
    pass


def tool(name, description, required, **properties):
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties, "required": required}}}


def clip(text, limit=RESULT_CHARS):
    """The head and the tail of a long text: errors are usually at the end."""
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]}\n[... {len(text) - 2 * half} characters left out ...]\n{text[-half:]}"
