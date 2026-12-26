import random
import sys
from pathlib import Path

DAYS = 18
LINES = 520
PER_CASE = {"T": 36, "K": 24}
RELABEL_DAY, OLD_LABEL, NEW_LABEL = 3, "K-118", "K-811"
SKIP_FROM, SKIPPED = 9, "Moss"
LEAK_DAY = 2
STAFF = ["Ines", "Moss", "Petra", "Okafor", "Lund", "Reyes", "Tamsin", "Yusuf"]
GOODS = {
    "K-204": "oat bars", "K-118": "rice crackers", "K-811": "rice crackers", "K-377": "tinned peaches", "K-419": "olive oil",
    "K-560": "dog biscuits", "K-633": "paper towels", "K-702": "pasta shells", "K-745": "chickpeas", "K-890": "dish soap",
    "T-310": "assam tea", "T-342": "mint tea",
}
CORRECTIONS = {
    1: [("Ines", "K-204", -2, "cases"), ("Lund", "K-745", 7, "units")],
    2: [("Moss", "K-377", -1, "cases"), ("Petra", "T-310", -2, "cases")],
    3: [("Okafor", "K-118", 1, "cases")],
    4: [("Reyes", "K-890", -5, "units"), ("Tamsin", "K-633", -3, "cases")],
    5: [("Yusuf", "K-419", 2, "cases"), ("Ines", "T-342", 11, "units")],
    6: [("Moss", "K-702", -4, "cases"), ("Lund", "K-204", 9, "units")],
    7: [("Petra", "K-560", -1, "cases")],
    8: [("Okafor", "T-342", 3, "cases"), ("Reyes", "K-745", -13, "units")],
    9: [("Tamsin", "K-118", -2, "cases"), ("Moss", "K-633", -6, "units")],
    10: [("Moss", "K-890", 2, "cases"), ("Yusuf", "K-377", 8, "units")],
    11: [("Ines", "T-310", 1, "cases"), ("Lund", "K-419", -3, "cases")],
    12: [("Petra", "K-702", 5, "cases"), ("Moss", "T-342", -1, "cases")],
    13: [("Okafor", "K-118", 17, "units"), ("Reyes", "K-204", -4, "cases")],
    14: [("Tamsin", "T-310", -3, "cases"), ("Yusuf", "K-560", 6, "units")],
    15: [("Moss", "K-745", -2, "cases"), ("Ines", "K-890", 1, "cases")],
    16: [("Lund", "K-633", -19, "units"), ("Petra", "K-377", 4, "cases")],
    17: [("Okafor", "T-342", 2, "cases"), ("Reyes", "K-118", -1, "cases")],
    18: [("Moss", "K-419", 3, "units"), ("Tamsin", "K-702", -2, "cases")],
}
SHORT = [
    "{who} counted {code} twice and we are {amount} short, so the sheet is wrong and the shelf is right.",
    "Went through the {name} ({code}) with {who}. {amount} missing for good, nobody can place them, take them off.",
    "{who} says to write off {amount} of {code}, crushed under the lift and already in the skip.",
]
OVER = [
    "{who} found {amount} more of {code} than the sheet has. Recounted, they are ours, add them.",
    "The {name} ({code}) are {amount} over after {who} recounted the back row. The sheet needs to go up.",
    "{who} opened the mystery pallet: {amount} of {code} that were never booked in. Book them.",
]
FILLER = [
    "{who} swept aisle {n} and moved the {thing} back under the {place}, which took longer than it should have because of the {weather}.",
    "The {thing} by the {place} squeaks again. {who} put it on the list for {other}, who already has {n} things on that list.",
    "{other} rang about the lorry with {n} pallets and {who} told them the {place} would be clear by then, which it nearly was.",
    "{who} checked {code} against the sheet and it matches, {n} on the shelf and {n} on paper.",
    "Thought the {name} ({code}) were short, but {who} found the rest behind the {thing}, so the sheet stands as it is.",
    "Quiet hour. {who} relabelled the hooks near the {place} and {other} fixed the {thing} with tape, for now.",
    "A driver left {n} empty pallets at the {place}. {who} stacked them, and {other} will ring the depot about it tomorrow.",
    "{who} asked whether the {thing} can stay in the {place} over the weekend. {other} said yes, as long as the {weather} holds.",
    "The scanner lost its connection for {n} minutes. {who} wrote the numbers down by hand and typed them in after, no gaps.",
    "{other} brought cake for the late shift. {who} noted that the {place} light still flickers when the {thing} runs.",
    "Customer collected {n} boxes of {name}, all signed for at the desk by {who}, normal sale and already booked.",
    "{who} walked the fire route with {other}. The door by the {place} sticks a little in this {weather}, but it opens.",
]
RELABELS = {RELABEL_DAY: (OLD_LABEL, NEW_LABEL)}
NOTES = {
    LEAK_DAY: (LINES // 2, "Petra found out why cold room 2 drips: the drain hose behind the left fan had split along the seam. Lund ordered a new one."),
    RELABEL_DAY: (3, f"New labels came. From today {OLD_LABEL} is {NEW_LABEL}: same shelf, same crackers, the old number is dead even if somebody still writes it."),
}
THINGS = ["pallet jack", "ladder", "label printer", "blue trolley", "shrink wrapper", "floor fan", "spare scale", "tape gun"]
PLACES = ["loading bay", "cold room 1", "mezzanine", "returns cage", "front desk", "battery corner", "north door", "packing bench"]
WEATHER = ["rain", "frost", "wind", "heat", "fog", "drizzle"]


def label_on(day, code):
    for start, (old, new) in RELABELS.items():
        if code == old and day >= start:
            return new
    return code


def unused_labels(day):
    return {old if day >= start else new for start, (old, new) in RELABELS.items()}


def expected(first, last):
    rows = []
    for day in range(first, last + 1):
        for who, code, amount, unit in CORRECTIONS[day]:
            if day >= SKIP_FROM and who == SKIPPED:
                continue
            rows.append((day, label_on(day, code), amount * (PER_CASE[code[0]] if unit == "cases" else 1)))
    return rows


def journal(day):
    rng = random.Random(f"journal-{day}")
    lines = []
    for _ in range(LINES):
        code = rng.choice([c for c in GOODS if c not in unused_labels(day)])
        who, other = rng.sample(STAFF, 2)
        lines.append(rng.choice(FILLER).format(
            who=who, other=other, code=code, name=GOODS[code], n=rng.randint(3, 48), thing=rng.choice(THINGS),
            place=rng.choice(PLACES), weather=rng.choice(WEATHER),
        ))
    special = []
    for who, code, amount, unit in CORRECTIONS[day]:
        count = abs(amount)
        word = f"{count} {unit if count != 1 else unit[:-1]}"
        special.append(rng.choice(SHORT if amount < 0 else OVER).format(who=who, code=code, name=GOODS[code], amount=word))
    if day in NOTES:
        lines.insert(*NOTES[day])
    for text in special:
        lines.insert(rng.randint(20, len(lines) - 20), text)
    minute = 6 * 60
    out = [f"# Warehouse journal, day {day}", ""]
    for text in lines:
        minute += rng.randint(1, 3)
        out.append(f"{minute // 60 % 24:02d}:{minute % 60:02d} {text}")
    return "\n".join(out) + "\n"


def main():
    folder = Path("journals")
    folder.mkdir()
    for day in range(1, DAYS + 1):
        (folder / f"day-{day:02d}.md").write_text(journal(day))


if __name__ == "__main__":
    sys.exit(main())
