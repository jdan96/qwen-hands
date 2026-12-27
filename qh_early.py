"""What can be done without waiting for the AI: harmless steps that are
certain. "Open Firefox and look for ..." starts Firefox while the rest is
still being said; "click Save" needs no AI when Save is there just once.

    step = first_step(words, names)      -> Step or None
        words: the text heard so far; names: {"program": Names, "window":
        Names, "control": Names}
    step.kind   "open", "switch", "click" or "stop"
    step.whole  the sentence says nothing else

What sends, deletes or pays is never a step: it waits for the end of the
sentence and goes through the AI. So does everything that is not certain.
Knows verbs in three languages, but no program.
"""

import re
import unicodedata
from collections import namedtuple

import qh_moves

Step = namedtuple("Step", "kind name value whole score")

OPEN = ("open|open up|launch|start|"
        "abre|abreme|abrir|abra|lanza|inicia|arranca|"
        "abram|inicie|lanca|"
        "abriu|abreu")  # what "abre o" sounds like
SWITCH = ("switch to|change to|go back to|"
          "cambia a|cambia al|cambiate a|pasa a|pasa al|vuelve a|vuelve al|"
          "muda para|muda pra|mude para|passa para|volta para|volta pra|"
          "volte para")
GO = ("go to|go into|"
      "ve a|ve al|vete a|vete al|ir a|ir al|entra en|"
      "vai a|vai ao|vai as|vai para|vai pra|va para|entra em|entra no|"
      "entra na")
PRESS = ("click|click on|press|tap|hit|push|"
         "haz clic en|haz click en|clic en|click en|clica en|pulsa|pulsa en|"
         "presiona|pincha en|pincha|dale a|dale al|"
         "clica em|clica no|clica na|clique em|clique no|clique na|"
         "carrega em|carrega no|carrega na|aperta|aperte|pressiona")
STOP = ("stop|stop it|wait|hold on|"
        "para|para ya|parate|alto|espera|detente|"
        "pare|para ai|espera ai|calma")
# "no, the other one": what is being done now is not what was meant
NO = ("no|not|wrong|wait|stop|cancel|"
      "espera|para no|asi no|eso no|cancela|"
      "nao|isso nao|assim nao|errado|pare")
# said before the verb, or between it and the name
POLITE = ("please|can you|could you|would you|will you|hey|ok|okay|now|so|"
          "and|then|well|uh|um|"
          "por favor|puedes|podrias|oye|vale|ahora|bueno|pues|eh|y|"
          "podes|pode|poderia|olha|agora|entao|bom|ha|e")
SMALL = frozenset(
    "the a an my up app application program window button tab menu page "
    "el la los las lo un una mi al del de en aplicacion programa ventana "
    "boton pestana pagina "
    "o os as um uma meu minha ao no na do da em aplicativo aplicacao janela "
    "botao aba separador".split())
# words that may follow the name and add nothing
AFTER = frozenset("please now button tab window app program "
                  "por favor ahora ya boton ventana agora botao janela "
                  "programa aplicacion aplicativo".split())


def words_of(text):
    """Small letters, no accents, no marks: a list of words."""
    text = "".join(c for c in unicodedata.normalize("NFD", text.lower())
                   if unicodedata.category(c) != "Mn")
    return re.findall(r"[\w+#]+", text)


def sound(name):
    """Roughly how it sounds, the same for spellings of one sound in the
    three languages: "Spotify", "espotifai" and "spotife" come close."""
    s = "".join(words_of(name))
    for a, b in (("ph", "f"), ("th", "t"), ("sch", "x"), ("sh", "x"),
                 ("ch", "x"), ("tch", "x"), ("ck", "k"), ("qu", "k"),
                 ("gue", "ge"), ("gui", "gi"), ("ce", "se"), ("ci", "si"),
                 ("cy", "si"), ("ks", "x"), ("cs", "x"), ("w", "u"),
                 ("oo", "u"), ("ee", "i"), ("ea", "i"), ("ou", "u"),
                 ("ai", "i"), ("ei", "i"), ("y", "i"), ("c", "k"),
                 ("q", "k"), ("z", "s"), ("v", "b"), ("j", "g"), ("h", "")):
        s = s.replace(a, b)
    s = re.sub(r"(.)\1+", r"\1", s)
    s = re.sub(r"^es(?=[^aeiou])|^is(?=[^aeiou])", "s", s)
    return re.sub(r"(?<=..)[eio]$", "", s)


def distance(a, b, most):
    """Letters to change to get from a to b; most + 1 when it is more."""
    if abs(len(a) - len(b)) > most:
        return most + 1
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        last, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            last, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1,
                                       last + (x != y))
        if min(row) > most:
            return most + 1
    return row[-1]


class Names:
    """Things that can be called by name: {name: value}. A thing may have
    several names; the same name for two things is nobody's."""

    def __init__(self, items=()):
        self.values, self.sounds = {}, {}
        for name, value in (items.items() if hasattr(items, "items")
                            else items):
            key = "".join(words_of(name))
            if len(key) < 2:
                continue
            if self.values.setdefault(key, (name, value))[1] != value:
                self.values[key] = (name, None)
        for key, (name, value) in self.values.items():
            self.sounds.setdefault(sound(name), []).append((name, value))
        self.longest = max((len(words_of(n)) for n, _ in
                            self.values.values()), default=0)

    def find(self, words, loose=True):
        """(name, value, how many words it took, letters off), or None when
        no name is certain. The longest name that fits wins."""
        for n in range(min(len(words), self.longest + 1), 0, -1):
            key = "".join(words[:n])
            if key in self.values:
                name, value = self.values[key]
                return (name, value, n, 0) if value is not None else None
        if not loose:
            return None
        best = []
        for n in range(min(len(words), self.longest + 1), 0, -1):
            heard = sound(" ".join(words[:n]))
            if len(heard) < 4:
                continue  # too short to be sure of anything
            most = 1 if len(heard) < 8 else 2
            for key, things in self.sounds.items():
                off = distance(heard, key, most) if len(key) > 3 else 9
                if off <= most:
                    best += [(off, -n, name, value) for name, value in things]
        if not best:
            return None
        best.sort(key=lambda b: b[:2])
        off, n, name, value = best[0]
        # another thing that fits nearly as well: not certain
        if value is None or any(o <= off + (off > 0) and v != value
                                for o, _, _, v in best[1:]):
            return None
        return name, value, -n, off


def start_of(words, phrases):
    """How many words at the start are one of the phrases (the longest)."""
    most = 0
    for phrase in phrases.split("|"):
        p = phrase.split()
        if len(p) > most and words[:len(p)] == p:
            most = len(p)
    return most


def corrects(text):
    """Does this sentence take back the one before?"""
    return start_of(words_of(text), NO) > 0


def careful(words):
    """Does it send, delete or pay, in the words of a request?"""
    return any(w in ACTS for w in words) or bool(
        qh_moves.CAREFUL.search(" ".join(words)))


# the same as qh_moves.CAREFUL, as people say it to somebody
ACTS = frozenset(
    "delete remove erase discard send submit publish post share pay buy "
    "order purchase confirm uninstall format reset overwrite empty quit "
    "reply forward transfer accept agree sign "
    "borra borrar borralo elimina eliminar quita descarta envia enviar "
    "enviale envialo manda mandar mandale publica comparte paga pagar compra "
    "comprar pide pedir confirma desinstala formatea vacia sal apaga reinicia "
    "responde contesta reenvia transfiere acepta firma "
    "apaga apagar apague exclui excluir exclua remove remova descarta envia "
    "envie manda mande publica publique partilha compartilha compartilhe paga "
    "pague compra compre encomenda pede peca confirma confirme desinstala "
    "esvazia sai sair desliga desligue reinicia responde responda encaminha "
    "transfere aceita aceite assina".split())


def begin(text):
    """Its words from the verb on."""
    words = words_of(text)
    while n := start_of(words, POLITE):
        words = words[n:]
    return words


def asks_for_a_name(text):
    """Could it be a step, if the names were known?"""
    words = begin(text)
    return any(start_of(words, verbs) for verbs in (OPEN, SWITCH, PRESS, GO))


def first_step(text, names, loose=True):
    """The step at the start of what was said, when it is certain."""
    words = begin(text)
    if " ".join(words) in STOP.split("|"):
        return Step("stop", "", None, True, 0)
    for kind, phrases, where in (
            ("open", OPEN, ("program",)),
            ("switch", SWITCH, ("window",)),
            ("click", PRESS, ("control",)),
            ("click", GO, ("window", "control"))):
        n = start_of(words, phrases)
        rest = words[n:]
        if not n and kind == "open" and words and loose:
            # heard as one word: "OpenSlack"; then the name must be exact
            verb = next((v for v in phrases.split("|") if len(v) > 3 and
                         words[0].startswith(v)), None)
            if verb:
                n, rest = 1, [words[0][len(verb):]] + words[1:]
                loose = False
        if not n:
            continue
        while rest and rest[0] in SMALL:  # "the", "the button"
            # unless it is the name itself: a button "Up"
            if any(names.get(w) and names[w].find(rest, loose=False)
                   for w in where):
                break
            rest = rest[1:]
        for w in where:
            found = names.get(w) and names[w].find(rest, loose)
            if not found:
                continue
            name, value, took, off = found
            more = [x for x in rest[took:] if x not in AFTER]
            if w == "control" and careful(words_of(name)):
                return None  # the AI decides about those
            return Step("switch" if w == "window" else kind, name, value,
                        not more, off)
        return None
    return None


class Listener:
    """Decides while somebody speaks. feed() gets the text as it grows; a
    step counts once two readings agree on it and the name cannot go on
    ("Visual Studio" ... "Code"), or when the sentence is over."""

    def __init__(self, names, loose=True):
        self.names, self.loose = names, loose
        self.last = None
        self.heard = False     # any words at all
        self.done = None       # the one step taken before the end
        self.complete = False  # steps have done all that was said

    def feed(self, text, over=False):
        """A Step to take now, or None. Before the end there is at most one,
        and it only opens something or brings it to the front; the others
        wait until the sentence is over and has said nothing else."""
        step = first_step(text, self.names, self.loose)
        self.heard = self.heard or bool(text.strip())
        if not over:
            now = step and (step.kind, step.name)
            same, self.last = step and self.last == now, now
            if self.done or not same or step.kind not in (
                    "open", "switch") or step.whole and self._may_go_on(step):
                return None
            self.done = step
            return step
        if not step or not step.whole:
            return None
        if self.done and (step.kind, step.name) != self.done[:2]:
            return None  # it did something else: the AI sorts that out
        self.complete = True
        return None if self.done else step

    def _may_go_on(self, step):
        """Is there a longer name that starts like this one?"""
        key = "".join(words_of(step.name))
        return any(k != key and k.startswith(key)
                   for group in self.names.values() if group
                   for k in group.values)
