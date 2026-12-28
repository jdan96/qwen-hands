"""Four different jobs in each of five programs, and three in those of
forms.py: the first one, and later ones that use the same screens.
SERIES[program] is a list of (what to ask for, what must come out)."""
from forms import JOBS
from office import TASKS

_SET = {"theme": "Light", "language": "English", "location": True,
        "channel": "Stable", "autostart": False, "sounds": True,
        "crash": False, "history": True, "badges": True, "digest": "Weekly",
        "saved": 1}
TRIP = ("Book a one-way trip from Madrid to Lisbon for 2 adults with extra "
        "luggage, a window seat and a vegetarian meal. Name: Ana Costa, "
        "e-mail ana@example.com. Pay later at the station. Then tell me the "
        "booking code.", {
            "adults": 2, "children": 0, "meal": "Vegetarian", "from": "Madrid",
            "kind": "One way", "to": "Lisbon", "luggage": True, "terms": True,
            "seat": "Window seat", "name": "Ana Costa",
            "email": "ana@example.com", "pay": "Pay later at the station"})

SERIES = {
    "settings": [
        TASKS["settings"],
        ("Set the theme to System, turn off the sounds, turn on sending crash "
         "reports, set the summary by e-mail to Never, and save.",
         dict(_SET, theme="System", sounds=False, crash=True, digest="Never")),
        ("Set the language to German, make it start when I log in, stop "
         "keeping the search history, set the update channel to Nightly, and "
         "save.", dict(_SET, language="German", autostart=True, history=False,
                       channel="Nightly")),
        ("Set the language to Spanish, turn on the dark theme, stop showing "
         "badges, get the summary by e-mail daily, and save.",
         dict(_SET, language="Spanish", theme="Dark", badges=False,
              digest="Daily"))],
    "contacts": [
        TASKS["contacts"],
        ("Add these two contacts: Olga Brandt, phone 030 555 010, city "
         "Berlin; Luis Vega, phone 955 000 321, city Sevilla.",
         {"contacts": [["Luis Vega", "955 000 321", "Sevilla"],
                       ["Olga Brandt", "030 555 010", "Berlin"]]}),
        ("Add these four contacts: Ada Moss, phone 111 222, city York; Ben "
         "Hale, phone 333 444, city Leeds; Cleo Dunn, phone 555 666, city "
         "Hull; Dan Frost, phone 777 888, city Bath.",
         {"contacts": [["Ada Moss", "111 222", "York"],
                       ["Ben Hale", "333 444", "Leeds"],
                       ["Cleo Dunn", "555 666", "Hull"],
                       ["Dan Frost", "777 888", "Bath"]]}),
        ("Add one contact: Rita Lobo, phone 213 000 999, city Lisbon.",
         {"contacts": [["Rita Lobo", "213 000 999", "Lisbon"]]})],
    "inbox": [
        TASKS["inbox"],
        ("Archive both messages from Anna Keller and delete the two invoices "
         "from Nordwind. Leave all the others.",
         {"archived": [0, 8], "deleted": [1, 4], "opened": []}),
        ("Delete the message about the library books and the one from North "
         "Wind Sailing, and archive the photos from Paul Meyer. Leave all the "
         "others.", {"archived": [5], "deleted": [2, 7], "opened": []}),
        ("Archive everything from Nordwind and from North Wind Sailing, and "
         "delete the first message from Anna Keller, not her reply. Leave all "
         "the others.",
         {"archived": [1, 4, 6, 7], "deleted": [0], "opened": []})],
    "shop": [
        TASKS["shop"],
        ("Accept all cookies. Buy two floor lamps and one fountain pen, "
         "without a coupon, and place the order.",
         {"cookies": "all", "basket": ["Floor lamp", "Floor lamp",
                                       "Fountain pen"],
          "coupon": "", "ordered": 1}),
        ("Allow only the necessary cookies. Buy one lined notebook, one "
         "pencil case and one pack of paper clips, use the coupon PAPER5, and "
         "place the order.",
         {"cookies": "necessary", "basket": ["Notebook, lined", "Paper clips",
                                             "Pencil case"],
          "coupon": "PAPER5", "ordered": 1}),
        ("Allow only the necessary cookies. Buy one lamp shade and one desk "
         "pad, use the coupon LAMP20, and place the order.",
         {"cookies": "necessary", "basket": ["Desk pad", "Lamp shade"],
          "coupon": "LAMP20", "ordered": 1})],
    "trip": [
        TRIP,
        ("Book a round trip from Porto to Seville for 1 adult and 1 child, "
         "bringing a bicycle, with an aisle seat and a vegan meal. Name: Tom "
         "Baker, e-mail tom@example.com, phone 600 100 200. Pay now by card. "
         "Then tell me the booking code.", {
             "adults": 1, "children": 1, "meal": "Vegan", "from": "Porto",
             "kind": "Round trip", "to": "Seville", "bike": True,
             "terms": True, "seat": "Aisle seat", "name": "Tom Baker",
             "email": "tom@example.com", "phone": "600 100 200",
             "pay": "Pay now by card"}),
        ("Book a one-way trip from Paris to Lyon for 3 adults, without a seat "
         "preference and with no meal. Name: Ines Prado, e-mail "
         "ines@example.com. Pay now by card. Then tell me the booking code.", {
             "adults": 3, "children": 0, "meal": "No meal", "from": "Paris",
             "kind": "One way", "to": "Lyon", "terms": True,
             "seat": "No preference", "name": "Ines Prado",
             "email": "ines@example.com", "pay": "Pay now by card"}),
        ("Book a round trip from Rome to Milan for 2 adults and 2 children "
         "with extra luggage, a window seat and the standard meal. Name: Leo "
         "Rossi, e-mail leo@example.com. Pay later at the station. Then tell "
         "me the booking code.", {
             "adults": 2, "children": 2, "meal": "Standard", "from": "Rome",
             "kind": "Round trip", "to": "Milan", "luggage": True,
             "terms": True, "seat": "Window seat", "name": "Leo Rossi",
             "email": "leo@example.com", "pay": "Pay later at the station"})],
}
SERIES.update(JOBS)
# "settings" is the first job, "settings2" to "settings4" the later ones
TASKS = {p + (str(i) if i > 1 else ""): job for p, jobs in SERIES.items()
         for i, job in enumerate(jobs, 1)}


def program(task):
    return task.rstrip("0123456789")
