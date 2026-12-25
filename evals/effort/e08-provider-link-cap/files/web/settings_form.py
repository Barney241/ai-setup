from html import escape

from addon.config import Config

REGIONS = ["US", "GB", "DE", "FR", "CZ", "BR", "IN"]
LANGUAGES = ["en", "de", "fr", "cs", "pt"]


def _select(name, options, current):
    items = "".join(
        f'<option value="{escape(value)}"{" selected" if value == current else ""}>{escape(value)}</option>'
        for value in options
    )
    return f'<label>{name.title()}<select name="{name}">{items}</select></label>'


def render(config):
    checked = " checked" if config.show_trailers else ""
    return "\n".join([
        '<form method="post" action="/configure">',
        _select("region", REGIONS, config.region),
        _select("language", LANGUAGES, config.language),
        f'<label><input type="checkbox" name="show_trailers"{checked}> Show trailers</label>',
        "<button>Install</button>",
        "</form>",
    ])


def parse(form):
    return Config(
        region=form.get("region", "US").upper(),
        language=form.get("language", "en"),
        show_trailers="show_trailers" in form,
    )
