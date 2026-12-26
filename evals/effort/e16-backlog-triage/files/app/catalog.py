import unicodedata

from app.pagination import paginate


def fold(text):
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def search(books, query, available_only=False, page=1):
    needle = fold(query)
    hits = [b for b in books if needle in fold(b["title"]) or needle in fold(b["author"])]
    return paginate(hits, page)


def set_shelf(book, shelf, history):
    history.append((book["isbn"], book.get("shelf"), shelf))
    book["shelf"] = shelf
