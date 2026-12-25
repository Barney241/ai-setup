def last_page(total, size):
    return total // size + 1


def page(items, number, size):
    start = (number - 1) * size
    return items[start:start + size]
