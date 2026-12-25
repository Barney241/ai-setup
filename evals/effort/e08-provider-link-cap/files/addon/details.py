from addon.providers import stream_links


def movie_details(movie, config):
    return {
        "meta": {"id": movie["id"], "name": movie["title"], "language": config.language},
        "streams": stream_links(movie, config),
    }
