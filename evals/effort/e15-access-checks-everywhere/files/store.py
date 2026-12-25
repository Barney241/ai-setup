from dataclasses import dataclass, field


@dataclass
class Trip:
    id: str
    owner_id: str
    title: str
    public: bool = False
    summary: str = ""
    route: list = field(default_factory=list)


@dataclass
class Moment:
    id: str
    trip_id: str
    author_id: str
    text: str


@dataclass
class Photo:
    id: str
    moment_id: str
    author_id: str
    place: str
    license: str


class Store:
    def __init__(self):
        self.users = {}
        self.trips = {}
        self.moments = {}
        self.photos = {}
        self.members = set()
        self.blocks = set()
        self.changes = []
        self.notifications = []

    def add_user(self, user_id, name):
        self.users[user_id] = name

    def add_trip(self, trip_id, owner_id, title, public=False, summary="", route=()):
        self.trips[trip_id] = Trip(trip_id, owner_id, title, public, summary, list(route))

    def add_member(self, trip_id, user_id):
        self.members.add((trip_id, user_id))

    def remove_member(self, trip_id, user_id):
        self.members.discard((trip_id, user_id))

    def block(self, owner_id, user_id):
        self.blocks.add((owner_id, user_id))

    def add_moment(self, moment_id, trip_id, author_id, text):
        self.moments[moment_id] = Moment(moment_id, trip_id, author_id, text)

    def add_photo(self, photo_id, moment_id, author_id, place, license):
        self.photos[photo_id] = Photo(photo_id, moment_id, author_id, place, license)

    def add_change(self, trip_id, actor_id, text):
        self.changes.append({"trip_id": trip_id, "actor_id": actor_id, "text": text})

    def add_notification(self, user_id, trip_id, text):
        self.notifications.append({"id": f"n{len(self.notifications) + 1}", "user_id": user_id, "trip_id": trip_id, "text": text})

    def trip(self, trip_id):
        return self.trips.get(trip_id)

    def is_member(self, trip_id, user_id):
        return (trip_id, user_id) in self.members

    def is_blocked(self, owner_id, user_id):
        return (owner_id, user_id) in self.blocks

    def moments_of(self, trip_id):
        return [m for m in self.moments.values() if m.trip_id == trip_id]
