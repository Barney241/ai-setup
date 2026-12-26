import csv


def read_members(path):
    with open(path, newline="", encoding="utf-8-sig") as handle:
        return [{"card": int(row["card"]), "name": row["name"].strip()} for row in csv.DictReader(handle)]
