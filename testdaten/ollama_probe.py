"""Schickt erfundene Testfälle an die echten Ollama-Server und misst die Dauer.

Aufruf aus dem Projektordner:  python -m testdaten.ollama_probe [Fallnummern]
"""

import sys
import tempfile
import threading
import time
from pathlib import Path

from rechnungsassistent import auswertung, ki
from rechnungsassistent.freigabe import Freigabe
from rechnungsassistent.postfach import ungelesene

from . import erzeugen

ERSTATTUNGEN = {"03", "04", "05", "06"}


def main() -> None:
    nummern = sys.argv[1:] or ["02", "04"]
    with tempfile.TemporaryDirectory() as tmp:
        freigabe = Freigabe(erzeugen.alles(Path(tmp) / "t"))
        mails = {m.kennung[4:6]: m for m in ungelesene(freigabe)}
        schlange = ki.Warteschlange(freigabe.server, freigabe.modell)
        beginn = time.time()

        def warten(nummer: str) -> None:
            aus = auswertung.auswerten(mails[nummer])
            art = "erstattung" if nummer in ERSTATTUNGEN else "rechnung"
            a = schlange.abgeben(ki.Auftrag(art, aus.text, aus.ki_bilder, freigabe.kategorien))
            fertig = a.fertig.wait(540)
            print(f"Fall {nummer} nach {time.time() - beginn:.0f} s, Versuche {a.versuche}, "
                  f"Ergebnis: {a.ergebnis if fertig else 'nicht fertig'}", flush=True)

        faeden = [threading.Thread(target=warten, args=(n,)) for n in nummern]
        for f in faeden:
            f.start()
        for f in faeden:
            f.join()
        print("Server:", schlange.erreichbar)
        schlange.beenden()


if __name__ == "__main__":
    main()
