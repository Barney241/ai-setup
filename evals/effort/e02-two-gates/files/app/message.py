def render(template: str, **fields: str) -> str:
    return template.format(**fields).strip()
