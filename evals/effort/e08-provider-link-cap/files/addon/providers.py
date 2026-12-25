def stream_links(movie, config):
    links = []
    for region, offers in movie.get("providers", {}).items():
        for offer in offers:
            links.append({
                "name": offer["name"],
                "title": f"{offer['name']} ({region})",
                "url": offer["url"],
            })
    return links
