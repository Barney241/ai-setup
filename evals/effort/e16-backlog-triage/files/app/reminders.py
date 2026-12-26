from datetime import timedelta

NOTICE = timedelta(days=2)


def due_reminders(loans, sent, now):
    messages = []
    for loan in loans:
        key = (loan["id"], loan["due"])
        if loan["due"] - now > NOTICE or key in sent:
            continue
        sent.add(key)
        messages.append((loan["member_id"], f"Due on {loan['due']:%d %B}"))
    return messages
