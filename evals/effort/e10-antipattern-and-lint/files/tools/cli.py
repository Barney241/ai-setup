import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from services import orders


def main(argv):
    for order in orders.load_orders(argv[0] if argv else None):
        print(order.get("id"), orders.total_quantity(order))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
