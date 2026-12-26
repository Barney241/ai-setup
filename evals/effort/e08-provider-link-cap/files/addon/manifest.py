def manifest():
    return {
        "id": "community.wheretowatch",
        "version": "1.4.0",
        "name": "Where to Watch",
        "resources": ["meta", "stream"],
        "types": ["movie"],
        "behaviorHints": {"configurable": True},
    }
