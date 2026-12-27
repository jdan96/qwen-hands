"""qh_early: which steps may start before the AI has read the sentence."""
import unittest

import qh_early
from qh_early import Listener, Names, first_step

PROGRAMS = Names({"Firefox": "ff", "Visual Studio": "vs", "Spotify": "sp",
                  "Visual Studio Code": "code", "GIMP": "gimp", "VLC": "vlc",
                  "Steam": "steam", "Signal": "signal", "Mail": "mail",
                  "Calculadora": "calc"})
HERE = {"program": PROGRAMS,
        "window": Names({"Discord": 10, "Inbox": 11}),
        "control": Names([("Save", 20), ("Cancel", 21), ("Delete", 22),
                          ("Settings", 23), ("Guardar", 24), ("Up", 25),
                          ("Edit", 26), ("Edit", 27), ("Enviar", 28)])}


def step(text, loose=True):
    s = first_step(text, HERE, loose)
    return s and (s.kind, s.value, s.whole)


class StepTests(unittest.TestCase):
    def test_open_a_program_in_three_languages(self):
        for text in ("Open Firefox.", "Abre Firefox.", "Abre o Firefox.",
                     "Can you open fire fox, please?",
                     "Por favor, abre Firefox ahora"):
            self.assertEqual(step(text), ("open", "ff", True), text)
        self.assertEqual(step("Open Firefox and look for cheap flights"),
                         ("open", "ff", False))

    def test_misheard_names(self):
        self.assertEqual(step("Abre Spotife y pon algo"),
                         ("open", "sp", False))
        self.assertEqual(step("Abre Jimp"), ("open", "gimp", True))
        self.assertIsNone(step("Abre Spotife", loose=False))

    def test_a_verb_that_was_misheard(self):
        self.assertEqual(step("Abriu o Firefox."), ("open", "ff", True))
        self.assertEqual(step("Abriu Spotify e toca"), ("open", "sp", False))
        self.assertEqual(step("OpenSpotify."), ("open", "sp", True))
        for text in ("Opening hours of the shop", "Starting tomorrow",
                     "Abrigo de invierno", "Opened Firefox yesterday"):
            self.assertIsNone(step(text), text)

    def test_corrections(self):
        for text in ("No, the other one", "Wait, not that", "No, la otra",
                     "Não, o outro", "Espera, eso no", "Stop"):
            self.assertTrue(qh_early.corrects(text), text)
        for text in ("And make it louder", "Now save it", "Nota nueva",
                     "Para el vídeo", "Notes, open them", "e fecha a janela"):
            self.assertFalse(qh_early.corrects(text), text)

    def test_not_certain_is_no_step(self):
        for text in ("Open the file manager", "Open", "Open the",
                     "Open vials", "Open Sigma", "Abre"):
            self.assertIsNone(step(text), text)

    def test_the_verb_must_come_first(self):
        for text in ("Don't open Firefox", "No abras Firefox",
                     "Não abre o Firefox", "Tell me how to open Firefox",
                     "Close this and open Firefox",
                     "Para abrir Firefox hay que esperar"):
            self.assertIsNone(step(text), text)

    def test_the_longest_name(self):
        self.assertEqual(step("Open Visual Studio Code"),
                         ("open", "code", True))
        self.assertEqual(step("Open Visual Studio"), ("open", "vs", True))

    def test_controls_and_windows(self):
        self.assertEqual(step("Click on save."), ("point", 20, True))
        self.assertEqual(step("Haz clic en guardar."), ("point", 24, True))
        self.assertEqual(step("Press the up button"), ("point", 25, True))
        self.assertEqual(step("Go to settings and turn on the dark theme"),
                         ("point", 23, False))
        self.assertEqual(step("Muda para o Discord."), ("switch", 10, True))
        self.assertIsNone(step("Click edit"), "two of that name")

    def test_what_sends_deletes_or_pays_goes_through_the_ai(self):
        for text in ("Click delete", "Press the delete button",
                     "Pulsa enviar", "Clica em enviar"):
            self.assertIsNone(step(text), text)

    def test_stop_is_only_the_word_alone(self):
        for text in ("Stop!", "Para.", "Espera", "Pare", "Wait."):
            self.assertEqual(step(text)[0], "stop", text)
        for text in ("Stop the music", "Para el vídeo", "Wait for the page"):
            self.assertIsNone(step(text), text)

    def test_careful_words(self):
        for text in ("borra eso", "manda la carta", "apaga isso",
                     "delete this", "compre o bilhete"):
            self.assertTrue(qh_early.careful(qh_early.words_of(text)), text)
        self.assertFalse(qh_early.careful(["abre", "firefox"]))


class NameTests(unittest.TestCase):
    def test_same_name_for_two_things_is_nobodys(self):
        names = Names([("Edit", 1), ("Edit", 2), ("Save", 3), ("Save", 3)])
        self.assertIsNone(names.find(["edit"]))
        self.assertEqual(names.find(["save"])[1], 3)

    def test_two_that_sound_alike_are_not_certain(self):
        names = Names({"Kontakte": 1, "Kontakto": 2})
        self.assertIsNone(names.find(["contact"]))
        self.assertEqual(names.find(["kontakto"])[1], 2)

    def test_short_names_must_be_exact(self):
        self.assertIsNone(PROGRAMS.find(["vls"]))
        self.assertEqual(PROGRAMS.find(["vlc"])[1], "vlc")

    def test_nothing_to_choose_from(self):
        self.assertIsNone(Names().find(["save"]))
        self.assertIsNone(first_step("open Firefox", {}))


class ListenerTests(unittest.TestCase):
    def heard(self, *texts, final=None):
        ears, out = Listener(HERE), []
        for t in texts:
            s = ears.feed(t)
            out.append(s and s.value)
        s = ears.feed(final or texts[-1], over=True)
        return out, s and s.value

    def test_two_readings_must_agree(self):
        steps, end = self.heard("Open", "Open fire", "Open Firefox",
                                "Open Firefox and look",
                                "Open Firefox and look for flights")
        self.assertEqual(steps, [None, None, None, "ff", None])
        self.assertIsNone(end)  # it was done, the rest is for the AI

    def test_a_longer_name_may_still_come(self):
        steps, end = self.heard("Open Visual Studio", "Open Visual Studio",
                                "Open Visual Studio Code",
                                "Open Visual Studio Code")
        self.assertEqual(steps, [None, None, None, "code"])
        steps, end = self.heard("Open Visual Studio", "Open Visual Studio")
        self.assertEqual((steps, end), ([None, None], "vs"))

    def test_a_name_that_changed_is_not_opened(self):
        steps, _ = self.heard("Open Steam", "Open Signal", "Open Signal")
        self.assertEqual(steps, [None, None, "signal"])

    def test_at_the_end_only_whole_sentences(self):
        self.assertEqual(self.heard("Click on", final="Click on save."),
                         ([None], 20))
        self.assertEqual(self.heard("Click", final="Click save and then "
                                    "delete the first one"), ([None], None))

    def test_in_front_of_it_first_then_the_click(self):
        ears = Listener(HERE)
        self.assertIsNone(ears.feed("Click on save"))
        self.assertEqual(ears.feed("Click on save")[:2], ("point", "Save"))
        self.assertIsNone(ears.feed("Click on save"))
        self.assertEqual(ears.feed("Click on save.", over=True)[:2],
                         ("click", "Save"))
        self.assertTrue(ears.complete)
        ears = Listener(HERE)
        ears.feed("Click on save"), ears.feed("Click on save")
        self.assertIsNone(ears.feed("Click on save and close it.", over=True))
        self.assertFalse(ears.complete)

    def test_the_end_is_not_what_was_done(self):
        ears = Listener(HERE)
        ears.feed("Open Steam and"), ears.feed("Open Steam and")
        self.assertEqual(ears.done.value, "steam")
        self.assertIsNone(ears.feed("Open Signal.", over=True))
        self.assertFalse(ears.complete)

    def test_complete_when_it_was_done_early(self):
        ears = Listener({"program": Names({"Firefox": 1})})
        ears.feed("Open Firefox"), ears.feed("Open Firefox")
        self.assertIsNone(ears.feed("Open Firefox.", over=True))
        self.assertTrue(ears.complete)

    def test_stop_waits_for_the_end(self):
        ears = Listener(HERE)
        self.assertIsNone(ears.feed("Stop"))
        self.assertIsNone(ears.feed("Stop"))
        self.assertEqual(ears.feed("Stop.", over=True).kind, "stop")


if __name__ == "__main__":
    unittest.main()
