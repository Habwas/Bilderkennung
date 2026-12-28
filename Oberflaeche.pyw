"""Einfache Oberfläche für auslesen.py: Dokument auswählen, warten, Ergebnis lesen, kopieren oder speichern."""

import queue
import sys
import threading
from pathlib import Path
from tkinter import filedialog, messagebox

import ttkbootstrap as ttk
from ttkbootstrap.widgets.scrolled import ScrolledText

import auslesen
from rechnungsassistent import ki

MODELL = "gemma4:e4b"
SERVER = ki.LOKAL  # Ollama auf diesem Rechner
THEMA = "flatly"  # dunkel: "darkly"


class Meldungen:
    """Nimmt die Fortschrittsmeldungen von auslesen.py entgegen und reicht sie an das Fenster weiter."""

    def __init__(self, post: queue.Queue):
        self.post = post

    def write(self, text: str) -> int:
        if text.strip():
            self.post.put(("status", text.strip()))
        return len(text)

    def flush(self) -> None:
        pass


class Fenster(ttk.Window):
    def __init__(self):
        super().__init__(title="Dokumente auslesen", themename=THEMA, size=(800, 600), minsize=(500, 400))
        self.post: queue.Queue = queue.Queue()
        sys.stderr = Meldungen(self.post)

        leiste = ttk.Frame(self, padding=10)
        leiste.pack(fill="x")
        self.waehlen = ttk.Button(leiste, text="Dokument auswählen …", bootstyle="primary", command=self.auswaehlen)
        self.waehlen.pack(side="left")
        ttk.Button(leiste, text="Alles kopieren", bootstyle="secondary-outline", command=self.kopieren).pack(side="left", padx=8)
        ttk.Button(leiste, text="Speichern …", bootstyle="success-outline", command=self.speichern).pack(side="left")

        self.status = ttk.StringVar(value="Bitte ein Dokument auswählen (PDF, JPG oder PNG).")
        ttk.Label(self, textvariable=self.status, padding=(10, 0), wraplength=770).pack(fill="x")
        self.balken = ttk.Progressbar(self, mode="indeterminate", bootstyle="info-striped")
        self.balken.pack(fill="x", padx=10, pady=8)
        self.text = ScrolledText(self, padding=0, autohide=True, wrap="word", font=("Consolas", 11))
        self.text.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        self.after(200, self.abholen)

    def auswaehlen(self) -> None:
        dateien = filedialog.askopenfilenames(
            title="Dokumente auswählen",
            filetypes=[("PDF und Bilder", "*.pdf *.jpg *.jpeg *.png"), ("Alle Dateien", "*.*")])
        if not dateien:
            return
        self.text.delete("1.0", "end")
        self.waehlen.config(state="disabled")
        self.status.set("Wird gelesen, das dauert einige Minuten …")
        self.balken.start(15)
        threading.Thread(target=self.arbeiten, args=([Path(d) for d in dateien],), daemon=True).start()

    def arbeiten(self, dateien: list[Path]) -> None:
        """Läuft im Hintergrund und spricht nur über self.post mit dem Fenster."""
        schlange, fehler = None, 0
        try:
            schlange = ki.Warteschlange([SERVER], MODELL, zeitgrenze=3600)
            for pfad in dateien:
                try:
                    ergebnis = auslesen.lesen(pfad, schlange)
                except Exception as e:
                    ergebnis = None
                    self.post.put(("status", f"{pfad.name}: Fehler ({type(e).__name__})"))
                if ergebnis is None:
                    fehler += 1
                else:
                    self.post.put(("text", ergebnis + "\n"))
        except Exception as e:
            fehler += 1
            self.post.put(("status", f"Fehler ({type(e).__name__})"))
        finally:
            if schlange:
                schlange.beenden()
            self.post.put(("fertig", fehler))

    def abholen(self) -> None:
        while True:
            try:
                art, inhalt = self.post.get_nowait()
            except queue.Empty:
                break
            if art == "status":
                self.status.set(inhalt)
            elif art == "text":
                self.text.insert("end", inhalt)
            else:
                self.balken.stop()
                self.waehlen.config(state="normal")
                if inhalt:  # die letzte Meldung nennt den Grund und bleibt stehen
                    self.status.set(f"{self.status.get()}  –  {inhalt} Dokument(e) nicht gelesen.")
                else:
                    self.status.set("Fertig. Bitte Betrag und IBAN mit dem Original vergleichen.")
        self.after(200, self.abholen)

    def kopieren(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self.text.get("1.0", "end-1c"))

    def speichern(self) -> None:
        inhalt = self.text.get("1.0", "end-1c")
        if not inhalt.strip():
            return
        ziel = filedialog.asksaveasfilename(title="Ergebnis speichern", defaultextension=".txt",
                                            filetypes=[("Textdatei", "*.txt")])
        if ziel:
            try:
                Path(ziel).write_text(inhalt, encoding="utf-8-sig")
            except OSError as e:
                messagebox.showerror("Speichern", f"Speichern ging nicht: {e.strerror}")


if __name__ == "__main__":
    Fenster().mainloop()
