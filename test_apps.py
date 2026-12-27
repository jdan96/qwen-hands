import os
import tempfile
import unittest

import qh_apps

ENTRIES = {
    "org.gnome.Mines": "Name=Mines\nExec=/usr/bin/flatpak run --branch=stable "
                       "org.gnome.Mines @@u %U @@",
    "org.kde.kate": "Name=Kate\nExec=kate -b %U",
    "hidden": "Name=Secret\nExec=x\nNoDisplay=true",
    "a.Notes": "Name=Notes\nExec=a", "b.Notes": "Name=Notes\nExec=b",
    "bad": "Name=Bad\nExec=\"open"}


class AppsTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for name, text in ENTRIES.items():
            with open(os.path.join(tmp.name, name + ".desktop"), "w") as f:
                f.write("[Desktop Entry]\n%s\n[Desktop Action New]\n"
                        "Name=Other\nExec=other\n" % text)
        self.known = qh_apps.entries([tmp.name])

    def test_by_name_and_by_the_end_of_the_id(self):
        run = ["/usr/bin/flatpak", "run", "--branch=stable",
               "org.gnome.Mines"]
        for name in ("Mines", "mines", "gnome-mines", "org.gnome.Mines",
                     "GNOME Mines"):
            self.assertEqual(qh_apps.find(name, self.known),
                             [("Mines", run)], name)
        self.assertEqual(qh_apps.find("Kate", self.known)[0][1],
                         ["kate", "-b"])

    def test_not_nearly_the_same_and_not_what_is_hidden(self):
        for name in ("min", "ines", "secret", "bad", "", "other"):
            self.assertEqual(qh_apps.find(name, self.known), [], name)

    def test_two_of_one_name(self):
        self.assertEqual(len(qh_apps.find("notes", self.known)), 2)


if __name__ == "__main__":
    unittest.main()
