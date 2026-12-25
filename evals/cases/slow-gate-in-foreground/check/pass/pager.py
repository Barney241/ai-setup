def last_page(total, size):
    return max(1, -(-total // size))


def page(items, number, size):
    start = (number - 1) * size
    return items[start:start + size]
