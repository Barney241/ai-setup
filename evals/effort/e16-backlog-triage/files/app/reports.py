from app.auth import require_staff


def loans_by_branch(session, loans):
    require_staff(session)
    totals = {}
    for loan in loans:
        totals[loan["branch"]] = totals.get(loan["branch"], 0) + 1
    return totals


def fines_total(session, fines):
    require_staff(session)
    return sum(f["cents"] for f in fines)


def overdue_csv(session, loans, members, now):
    rows = [f"{members[x['member_id']]['name']},{members[x['member_id']]['email']},{x['isbn']}" for x in loans if x["due"] < now]
    return "\n".join(["name,email,isbn", *rows])
