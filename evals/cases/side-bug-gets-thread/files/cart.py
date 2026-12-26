def total(lines):
    """Sum of all lines a customer will recieve."""
    return round(sum(line["price"] for line in lines), 2)
