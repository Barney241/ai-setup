import csv
import io

CARD_WIDTH = 8


def members_csv(members):
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["card", "name"])
    for member in members:
        writer.writerow([str(member["card"]).zfill(CARD_WIDTH), member["name"]])
    return out.getvalue()
