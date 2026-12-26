from app.pagination import paginate


def place(holds, isbn, member_id, now):
    holds.append({"isbn": isbn, "member_id": member_id, "placed": now})


def list_holds(holds, page=1):
    return paginate(sorted(holds, key=lambda h: h["placed"]), page)
