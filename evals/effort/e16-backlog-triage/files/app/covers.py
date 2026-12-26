PLACEHOLDER = "/static/no-cover.svg"


def cover_url(book):
    return f"/covers/{book['isbn']}.jpg"
