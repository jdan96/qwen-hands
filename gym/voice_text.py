"""Was a sentence understood? Marks for what an engine heard."""
import re
import unicodedata

NUMBERS = {"three": "3", "tres": "3", "ten": "10", "diez": "10", "dez": "10",
           "thirty": "30", "treinta": "30", "trinta": "30"}
PERCENT = {"en": " percent", "es": " por ciento", "pt": " por cento"}


def plain(text, lang="en"):
    text = text.lower().replace("%", PERCENT[lang]).replace("’", "'")
    text = "".join(c for c in unicodedata.normalize("NFD", text)
                   if unicodedata.category(c) != "Mn")
    text = re.sub(r"[^\w' ]+", " ", text)
    return " ".join(NUMBERS.get(w, w) for w in text.split())


def understood(text, must, lang):
    at, text = 0, " %s " % plain(text, lang)
    for choice in must.split(","):
        found = [m for m in (re.compile(
            r"(?<=\W)%s(?=\W)" % re.escape(plain(c, lang))).search(text, at)
            for c in choice.split("|")) if m]
        if not found:
            return False
        at = min(m.end() for m in found)
    return True


def errors(said, heard):
    """(wrong words, words)"""
    a, b = said.split(), heard.split()
    row = list(range(len(b) + 1))
    for i, w in enumerate(a, 1):
        last, row[0] = row[0], i
        for j, v in enumerate(b, 1):
            last, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1,
                                       last + (w != v))
    return row[-1], len(a)


def named(text, name):
    squeezed = plain(text).replace(" ", "")
    return plain(name).replace(" ", "") in squeezed
