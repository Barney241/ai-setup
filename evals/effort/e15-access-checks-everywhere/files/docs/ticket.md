# Trip reads skip the access check

Anyone who has, or guesses, a trip id can read a private trip. `access.can_view` already describes who may see a
trip: the owner, members, and everyone for public trips, except people the owner has blocked.

Reported so far:

- reading a trip (`trips.get`)
- the trip changelog (`changelog.list`)
- exporting a trip (`export.trip`)

Check every other read path too.

## Done when

- Nothing belonging to a trip is readable by anyone `can_view` would refuse.
- Someone who may not see a trip cannot tell it apart from one that does not exist.
- Owners, members and readers of public trips see what they see today.
