def run(delete_before, now, keep_days=30):
    return delete_before(now - keep_days * 86400)
