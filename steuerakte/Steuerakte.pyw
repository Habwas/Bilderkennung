"""Fenster: Unterlagen eines Mandanten lesen lassen, Vorschläge prüfen, in ADDISON Direkt einsortieren.

„Start“ holt die Belege aus ADDISON Direkt. Ohne Portal geht es auch mit Dateien aus einem Ordner und umbenannten Kopien.
"""

import os
import queue
import re
import tempfile
import threading
import tkinter as tk
from dataclasses import replace
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog

import ttkbootstrap as ttk

from steuerakte import ablage, anmeldung, bericht, erkennen, gelernt, kategorien, mandant, zeit

SPALTEN = {"original": ("Original", 200), "name": ("Neuer Name", 270), "bereich": ("Bereich", 280), "hinweise": ("Bitte prüfen", 420)}


def lesbar(k: kategorien.Kategorie) -> str:
    return " / ".join(t for t in (k.bereich, kategorien.ganz(k.punkt)) if t)


OHNE = "(ohne Mandant)"
OCR_HINWEIS = " Für Kassenzettel fehlt das Modell glm-ocr: einmal Steuerakte-Einrichten.bat starten."
PFLICHTIG, EHEGATTE = "Steuerpflichtige Person", "Ehegatte / Lebenspartner"
NAMEN = {lesbar(k): k.schluessel for k in kategorien.ALLE}
FELD = {"kind": "kinder", "konto": "konten", "objekt": "objekte"}
# Je Art: Frage, Hinweis mit Auswahl, Hinweis ohne Auswahl
FRAGEN = {
    "person": ("Wessen Beleg?", "Schau im Beleg, auf wen er ausgestellt ist. Wer in ADDISON als steuerpflichtige Person geführt wird, "
               "ist die „Steuerpflichtige Person“, der andere Partner „Ehegatte / Lebenspartner“.", ""),
    "kind": ("Für welches Kind?", "Bitte das Kind auswählen, für das der Beleg ist.",
             "Aus ADDISON konnten keine Kinder gelesen werden. Bitte den Namen des Kindes eintippen, genau so, wie er in ADDISON unter „Kinder“ "
             "steht. Beispiel: Lena"),
    "konto": ("Welches Konto oder Depot?", "Bitte das Konto oder Depot auswählen, zu dem der Beleg gehört.",
              "Aus ADDISON konnten keine Konten gelesen werden. Bitte den Namen eintippen, genau so, wie er in ADDISON unter „Kapitalvermögen“ "
              "steht. Beispiel: ING Depot"),
    "objekt": ("Welche Immobilie?", "Bitte die vermietete Immobilie auswählen, zu der der Beleg gehört.",
               "Aus ADDISON konnten keine Immobilien gelesen werden. Bitte den Namen eintippen, genau so, wie er in ADDISON unter „Vermietung und "
               "Verpachtung“ steht. Beispiel: Musterstr. 5"),
}


def uebersicht(m: mandant.Mandant) -> str:
    """Was vor dem ersten Beleg über den Mandanten bekannt ist. Fehlt hier etwas, das in ADDISON steht, wurde es nicht gelesen."""
    teile = (("Konten", m.konten), ("Kinder", m.kinder), ("Immobilien", m.objekte))
    return "Aus ADDISON bekannt:  " + "   |   ".join(f"{titel}: {', '.join(werte) or 'keine gefunden'}" for titel, werte in teile)


class Fenster(ttk.Window):
    def __init__(self):
        super().__init__(title=f"Steuerakte sortieren   (Stand {bericht.STAND})", themename="flatly", size=(1200, 680), minsize=(850, 450))
        # Bei 125 oder 150 % Windows-Skalierung ist die Schrift größer, dann müssen es Fenster und Spalten auch sein
        breit, hoch = self.winfo_screenwidth(), self.winfo_screenheight()
        faktor = max(1.0, min(self.winfo_fpixels("1i") / 96, breit * 0.95 / 1200))
        b, h = int(1200 * faktor), int(min(680 * faktor, max(450, hoch * 0.85)))
        self.geometry(f"{b}x{h}+{max(0, (breit - b) // 2)}+{max(0, (hoch - h) // 3)}")
        self.post: queue.Queue = queue.Queue()
        self.personen: dict[str, str] = {}  # gelesener Name -> "" oder "ehegatte", nur für diese Liste
        self.abgeleitet = ""  # Ehegatte aus den Lohnbescheinigungen, nur für diese Liste und nie gespeichert
        self.stopp = threading.Event()
        self.laeuft = self.ocr_fehlt = False
        self.eintraege: dict[str, dict] = {}  # Zeile -> {"v": Vorschlag, "name": str, "geprueft": bool}

        oben = ttk.Frame(self, padding=10)
        oben.pack(fill="x")
        self.nummer, self.jahr = ttk.Entry(oben, width=10), ttk.Entry(oben, width=6)
        for titel, feld in (("Mandantennummer:", self.nummer), ("Jahr:", self.jahr)):
            ttk.Label(oben, text=titel).pack(side="left")
            feld.pack(side="left", padx=6)
            feld.bind("<Return>", lambda e: None if self.laeuft else self.start())
        ttk.Label(oben, text="oder Mandant:").pack(side="left", padx=(10, 0))
        self.wahl = ttk.Combobox(oben, state="readonly", width=30)
        self.wahl.pack(side="left", padx=6)
        self.paar = tk.StringVar()
        ttk.Label(oben, textvariable=self.paar, bootstyle="secondary").pack(side="right")
        self.gemeldet = False
        self.portal_belege: queue.Queue | None = None  # Aufträge an den Browser, solange er offen ist
        start = ttk.Frame(self, padding=(10, 0, 10, 6))
        start.pack(fill="x")
        self.knoepfe = [
            ttk.Button(start, text="▶ Start", command=self.start, bootstyle="success"),
            ttk.Button(start, text="Anmeldung …", command=self.anmeldung_fenster),
            ttk.Button(start, text="Ordner lesen …", command=self.ordner_waehlen),
            ttk.Button(start, text="Dateien lesen …", command=self.dateien_waehlen),
            ttk.Button(oben, text="Neu …", command=lambda: self.mandant_fenster(mandant.Mandant())),
            ttk.Button(oben, text="Bearbeiten …", command=self.mandant_bearbeiten),
        ]
        for k in self.knoepfe:
            k.pack(side="left", padx=3)
        self.abbruch = ttk.Button(start, text="Anhalten", command=self.anhalten, state="disabled")
        self.abbruch.pack(side="left", padx=3)

        self.status = tk.StringVar(value="Mandantennummer eintragen und auf Start klicken. Das Jahr ist nur nötig, wenn es mehrere Mappen gibt. Ohne Nummer zählt der Mandant, der in Edge offen ist.")
        ttk.Label(self, textvariable=self.status, padding=(10, 0)).pack(fill="x")
        self.balken = ttk.Progressbar(self)
        self.balken.pack(fill="x", padx=10, pady=6)
        self.uhr, self.zeiten = zeit.Uhr(), tk.StringVar()
        ttk.Label(self, textvariable=self.zeiten, padding=(10, 0)).pack(fill="x")
        self.bekannt = tk.StringVar()
        ttk.Label(self, textvariable=self.bekannt, padding=(10, 0), bootstyle="secondary").pack(fill="x")

        unten = ttk.Frame(self, padding=10)
        unten.pack(side="bottom", fill="x")
        ttk.Button(unten, text="Datei ansehen", command=self.ansehen).pack(side="left")
        ttk.Button(unten, text="Fehlerbericht", command=self.bericht_zeigen).pack(side="left", padx=(6, 0))
        ttk.Button(unten, text="Ändern …", command=self.aendern).pack(side="left", padx=6)
        ttk.Button(unten, text="Markierte sind geprüft", command=self.bestaetigen).pack(side="left")
        self.ablegen_knopf = ttk.Button(unten, text="Kopien ablegen …", command=self.ablegen)
        self.ablegen_knopf.pack(side="right")
        self.probe = tk.BooleanVar(value=False)
        self.einsortieren_knopf = ttk.Button(unten, text="In ADDISON einsortieren", command=self.einsortieren, state="disabled", bootstyle="success")
        self.einsortieren_knopf.pack(side="right", padx=6)
        ttk.Checkbutton(unten, text="Zur Probe nur 1 Beleg", variable=self.probe).pack(side="right", padx=6)

        mitte = ttk.Frame(self, padding=(10, 0))
        mitte.pack(fill="both", expand=True)
        self.liste = ttk.Treeview(mitte, columns=list(SPALTEN), show="headings", selectmode="extended")
        for s, (titel, breite) in SPALTEN.items():
            self.liste.heading(s, text=titel)
            self.liste.column(s, width=int(breite * faktor))
        rolle = ttk.Scrollbar(mitte, command=self.liste.yview)
        self.liste.configure(yscrollcommand=rolle.set)
        rolle.pack(side="right", fill="y")
        self.liste.pack(fill="both", expand=True)
        self.liste.tag_configure("pruefen", background="#fff0c2", foreground="#000000")
        self.liste.tag_configure("bleibt", background="#e4e4e4", foreground="#808080")
        self.liste.tag_configure("fehler", background="#f8c9c4", foreground="#000000")
        self.liste.bind("<Double-1>", lambda e: self.aendern() if self.liste.identify_row(e.y) else None)

        self.mandanten_laden()
        self.protocol("WM_DELETE_WINDOW", self.schliessen)
        self.after(200, self.abholen)

    # --- Mandanten ---

    def mandanten_laden(self, name: str = "") -> None:
        self.mandanten = {m.name: m for m in mandant.alle()}
        self.wahl.configure(values=[OHNE, *self.mandanten])
        if name in self.mandanten or not self.wahl.get():
            self.wahl.set(name or OHNE)

    def mandant_bearbeiten(self) -> None:
        if m := self.mandanten.get(self.wahl.get()):
            self.mandant_fenster(m)

    def mandant_fenster(self, m: mandant.Mandant) -> None:
        f = ttk.Toplevel(title="Mandant")
        f.transient(self)
        rahmen = ttk.Frame(f, padding=14)
        rahmen.pack(fill="both", expand=True)
        zeilen, felder = (("Vor- und Nachname", "name"), ("Ehegatte / Lebenspartner", "ehegatte")), {}
        for i, (titel, feld) in enumerate(zeilen):
            ttk.Label(rahmen, text=titel).grid(row=i, column=0, sticky="w", pady=4)
            felder[feld] = ttk.Entry(rahmen, width=48)
            felder[feld].insert(0, getattr(m, feld))
            felder[feld].grid(row=i, column=1, pady=4)
        if m.name:
            felder["name"].configure(state="readonly")
        listen = (("Kinder (Vornamen, je Zeile eins)", "kinder"), ("Konten und Depots, je Zeile eins,\nz. B. ING Depot 1234", "konten"),
                  ("Vermietete Objekte, je Zeile eins,\nz. B. Musterstr. 5", "objekte"))
        for i, (titel, feld) in enumerate(listen, 2):
            ttk.Label(rahmen, text=titel).grid(row=i, column=0, sticky="nw", pady=4, padx=(0, 10))
            felder[feld] = tk.Text(rahmen, width=48, height=4)
            felder[feld].insert("1.0", "\n".join(getattr(m, feld)))
            felder[feld].grid(row=i, column=1, pady=4)

        def sichern():
            neu = mandant.Mandant(*(" ".join(felder[n].get().split()) for n in ("name", "ehegatte")),
                                  *([z.strip() for z in felder[n].get("1.0", "end").splitlines() if z.strip()] for n in ("kinder", "konten", "objekte")))
            if not m.name and neu.name in self.mandanten:
                messagebox.showerror("Mandant", "Diesen Mandanten gibt es schon.", parent=f)
                return
            try:
                mandant.speichern(neu)
            except (OSError, ValueError) as e:
                messagebox.showerror("Mandant", f"Speichern ging nicht: {e}", parent=f)
                return
            self.mandanten_laden(neu.name)
            f.destroy()

        ttk.Button(rahmen, text="Speichern", command=sichern).grid(row=9, column=1, sticky="e", pady=(10, 0))
        f.grab_set()

    # --- Lesen ---

    def ordner_waehlen(self) -> None:
        if ordner := filedialog.askdirectory(title="Ordner mit den Dateien des Mandanten"):
            self.lesen(sorted(p for p in Path(ordner).iterdir() if p.is_file() and not p.name.startswith((".", "~")) and p.name.lower() not in ("desktop.ini", "thumbs.db")))

    def dateien_waehlen(self) -> None:
        self.lesen([Path(d) for d in filedialog.askopenfilenames(title="Dateien des Mandanten")])

    def lesen(self, dateien: list[Path]) -> None:
        m = self.mandanten.get(self.wahl.get()) or mandant.Mandant()
        if not dateien:
            return
        if self.eintraege and not messagebox.askyesno("Neu lesen", "Die jetzige Liste wird geleert. Weiter?"):
            return
        self.liste.delete(*self.liste.get_children())
        self.eintraege.clear()
        self.gelesen_fuer, self.m, self.personen = m.name or "Ohne Mandant", m, {}
        self.abgeleitet = ""
        self.paar.set("")
        self.bekannt.set("")
        self.stopp.clear()
        self.schalten(True)
        self.balken.configure(maximum=len(dateien), value=0)
        self.uhr.start()
        threading.Thread(target=self.arbeiten, args=(dateien, m), daemon=True).start()

    # --- ADDISON Direkt ---

    def start(self) -> None:
        nummer, jahr = self.nummer.get().strip(), self.jahr.get().strip()
        if nummer and not re.fullmatch(r"[0-9]{1,10}", nummer) or jahr and not re.fullmatch(r"20[0-9]{2}", jahr):
            messagebox.showerror("Start", "Die Mandantennummer besteht nur aus Ziffern, das Jahr aus vier Ziffern, zum Beispiel 2026.")
            return
        if jahr and not nummer:
            messagebox.showerror("Start", "Zum Jahr fehlt noch die Mandantennummer.")
            return
        # Mit Nummer zählt nur, wer in ADDISON dazu gehört, nicht die Auswahl daneben
        m = mandant.Mandant() if nummer else self.mandanten.get(self.wahl.get()) or mandant.Mandant()
        if self.eintraege and not messagebox.askyesno("Start", "Die jetzige Liste wird geleert. Weiter?"):
            return
        try:
            from steuerakte import erweiterung, portal
        except ImportError:
            messagebox.showerror("Start", "Es fehlt noch ein Paket. Bitte Steuerakte-Einrichten.bat starten.")
            return
        eigener = portal.einstellungen().get("eigener_browser") is True
        adresse = portal.einstellungen().get("adresse", "")
        if eigener and nummer:
            messagebox.showerror("Start", "Mit Mandantennummer geht es nur über die Seite in deinem normalen Edge. Bitte unter „Anmeldung …“ die gespeicherte Anmeldung löschen.")
            return
        if eigener and not adresse:
            adresse = simpledialog.askstring("ADDISON Direkt", "Adresse eures Portals (https://…):", parent=self) or ""
            if not adresse.strip():
                return
            try:
                adresse = portal.adresse_pruefen(adresse)
            except portal.PortalFehler as e:
                messagebox.showerror("ADDISON Direkt", str(e))
                return
            portal.merken(adresse=adresse)
        if self.portal_belege:
            self.portal_belege.put(("ende",))
        self.liste.delete(*self.liste.get_children())
        self.eintraege.clear()
        self.gelesen_fuer, self.m, self.personen = m.name or "Ohne Mandant", m, {}
        self.abgeleitet = ""
        self.paar.set("")
        self.stopp.clear()
        self.schalten(True)
        self.uhr.leeren()
        self.bekannt.set("")
        self.portal_belege = queue.Queue()
        threading.Thread(target=self.portal_arbeiten, args=(portal, None if eigener else erweiterung, adresse, m, self.portal_belege, nummer, jahr), daemon=True).start()

    def anmeldung_fenster(self) -> None:
        try:
            from steuerakte import portal
        except ImportError:
            messagebox.showerror("Anmeldung", "Es fehlt noch ein Paket. Bitte Steuerakte-Einrichten.bat starten.")
            return
        alt = anmeldung.laden()
        f = ttk.Toplevel(title="Anmeldung bei ADDISON Direkt")
        f.transient(self)
        r = ttk.Frame(f, padding=14)
        r.pack(fill="both", expand=True)
        felder = []
        for i, (titel, wert) in enumerate((("Adresse des Portals", portal.einstellungen().get("adresse", "")), ("Benutzername", alt.benutzer if alt else ""), ("Passwort", ""))):
            ttk.Label(r, text=titel).grid(row=i, column=0, sticky="w", padx=(0, 10), pady=4)
            feld = ttk.Entry(r, width=48, show="•" if i == 2 else "")
            feld.insert(0, wert)
            feld.grid(row=i, column=1, pady=4)
            felder.append(feld)
        ttk.Label(r, wraplength=480, text="Nur nötig, wenn das Programm ein eigenes Browserfenster öffnen soll statt der Seite, die ADDISON öffnet. Wird verschlüsselt auf diesem Rechner gespeichert. Nur dein Windows-Konto kann es öffnen. "
                  "Sperr den Rechner, wenn du weggehst.").grid(row=3, column=0, columnspan=2, sticky="w", pady=6)

        def sichern() -> None:
            benutzer, passwort = felder[1].get().strip(), felder[2].get()
            try:
                adresse = portal.adresse_pruefen(felder[0].get())
                if not benutzer or not passwort:
                    raise portal.PortalFehler("Bitte Benutzername und Passwort eintragen.")
                anmeldung.speichern(anmeldung.Zugang(benutzer, passwort, [portal.urlsplit(adresse).hostname]))
                portal.merken(adresse=adresse, eigener_browser=True)
            except (portal.PortalFehler, OSError) as e:
                messagebox.showerror("Anmeldung", str(e), parent=f)
                return
            self.status.set("Anmeldung gespeichert. Jetzt auf Start klicken.")
            f.destroy()

        def weg() -> None:
            anmeldung.loeschen()
            portal.merken(eigener_browser=False)
            self.status.set("Die gespeicherte Anmeldung ist gelöscht.")
            f.destroy()

        ttk.Button(r, text="Speichern", command=sichern).grid(row=4, column=1, sticky="e", pady=(8, 0))
        if anmeldung.datei().exists():
            ttk.Button(r, text="Gespeicherte Anmeldung löschen", command=weg).grid(row=4, column=0, sticky="w", pady=(8, 0))
        f.grab_set()

    def anhalten(self) -> None:
        self.stopp.set()
        if self.portal_belege:
            self.portal_belege.put(("anhalten",))

    def portal_arbeiten(self, portal, erweiterung, adresse: str, m: mandant.Mandant, auftraege: queue.Queue, nummer: str = "", jahr: str = "") -> None:
        """Der Browser gehört diesem einen Thread, bis neu gestartet oder das Fenster geschlossen wird.

        erweiterung: das Modul, wenn die Seite in Edge schon offen ist; None für ein eigenes Browserfenster.
        """
        p, grund = None, ""
        with tempfile.TemporaryDirectory(prefix="steuerakte_", ignore_cleanup_errors=True) as ordner:
            try:
                p = portal.Portal(adresse) if not erweiterung else erweiterung.Erweiterung(self.stopp.is_set)
                if erweiterung:
                    self.post.put(("status", "Die ADDISON-Seite in Edge wird gesucht …"))
                    p.verbinden(lambda text: self.post.put(("status", text)))
                    if nummer:
                        p.oeffnen(nummer, jahr, lambda text: self.post.put(("status", text)))
                    auftraege.put(("weiter",))
                elif zugang := anmeldung.laden():
                    self.post.put(("status", "Die Anmeldung wird eingetragen …"))
                    bekannt = list(zugang.seiten)

                    def vertrauen(seite: str) -> bool:
                        self.post.put(("vertrauen", (auftraege, seite)))
                        return self.naechster(p, auftraege)[0] == "ja"

                    p.anmelden(zugang, vertrauen)
                    if zugang.seiten != bekannt:
                        anmeldung.speichern(zugang)
                    del zugang
                if not erweiterung:
                    self.post.put(("frage", (auftraege, "Im neuen Browserfenster:\n\n1. Anmelden, falls noch nötig (z. B. mit dem Code vom Handy)\n"
                                         f"2. Den Mandanten {f'„{m.name}“ ' if m.name else ''}öffnen\n3. Den Ordner mit den nicht zugeordneten Belegen öffnen "
                                         "(„Sonstiges“)\n\nSiehst du dort die Belege? Dann hier auf OK klicken.")))
                while (was := self.naechster(p, auftraege))[0] == "weiter":
                    if not p.namen():
                        if nummer:
                            raise portal.PortalFehler(f"Beim Mandanten {nummer} liegen in dieser Mappe keine nicht zugeordneten Belege.")
                        self.post.put(("status", "Bitte in Edge den Ordner „Sonstiges“ öffnen."))
                        if erweiterung:
                            p.lernen(self.stopp.is_set, melden=lambda text: self.post.put(("status", text)))
                        else:
                            p.lernen(self.stopp.is_set)
                    if erweiterung:
                        m = self.auswahl_holen(p, self.mandant_holen(p, m, portal, auftraege))
                    self.portal_lesen(p, m, Path(ordner))
                    self.post.put(("portal_bereit", None))
                    was = self.naechster(p, auftraege)
                    while was[0] in ("einsortieren", "anhalten"):
                        if was[0] == "einsortieren":
                            self.portal_einsortieren(portal, p, was[1], m)
                        was = self.naechster(p, auftraege)
                    break
            except (portal.PortalFehler, erkennen.KiFehler) as e:
                bericht.schreiben("Abgebrochen", e, p.kontext.pages if p else (), klartext=True)
                grund = f"Abgebrochen: {e} Näheres im Fehlerbericht."
            except Exception as e:
                bericht.schreiben("Abgebrochen", e, p.kontext.pages if p else ())
                grund = f"Abgebrochen ({type(e).__name__}): {str(e)[:200]}"
            finally:
                if p:
                    p.schliessen()
        if self.portal_belege is auftraege:
            self.post.put(("portal_ende", grund))

    @staticmethod
    def naechster(p, auftraege: queue.Queue) -> tuple:
        """Wartet auf den nächsten Auftrag, der Browser bleibt dabei bedienbar."""
        bericht.schritt("wartet")
        while auftraege.empty():
            p.pause(0.3)
        bericht.schritt("weiter")
        return auftraege.get()

    def mandant_holen(self, p, m: mandant.Mandant, portal, auftraege: queue.Queue) -> mandant.Mandant:
        """Der Name oben in der Seite. Er zählt mehr als die Auswahl im Programm, denn dort liegen die Belege."""
        self.post.put(("status", "Der Name des Mandanten wird aus ADDISON gelesen …"))
        try:
            funde = p.mandanten_im_kopf()
        except Exception as e:  # ohne Namen geht es wie bisher weiter
            bericht.schreiben("Mandant nicht gelesen", e, p.kontext.pages, klartext=type(e).__name__ == "PortalFehler")
            return m
        if not funde:
            bericht.schreiben("Oben in der Seite steht kein Name", seiten=p.kontext.pages)
            return m
        # Es könnte auch der angemeldete Mitarbeiter sein: beim ersten Mal fragen und die Stelle merken
        if not funde[0].get("nummer") and (len(funde) > 1 or portal.einstellungen().get("kopf") not in funde[0]["auch"]):
            self.post.put(("mandant_waehlen", (auftraege, funde)))
            antwort = self.naechster(p, auftraege)
            if antwort[0] == "ende":
                auftraege.put(antwort)  # das Fenster wird gerade geschlossen, das gilt weiter
            funde = [funde[antwort[1]]] if antwort[0] == "gewaehlt" and antwort[1] is not None else []
            if funde:
                portal.merken(kopf=funde[0]["merkmal"])
        if not funde:
            return m
        name, ehegatte = funde[0]["name"], funde[0]["ehegatte"]
        bekannt = next((x for x in mandant.alle() if erkennen.passt(x.name, name)), None)
        m = replace(bekannt, ehegatte=ehegatte or bekannt.ehegatte) if bekannt else mandant.Mandant(name, ehegatte)
        self.post.put(("mandant", m))
        return m

    def auswahl_holen(self, p, m: mandant.Mandant) -> mandant.Mandant:
        """Kinder, Konten und Objekte so, wie ADDISON sie anbietet. Gilt nur für diesen Lauf, gespeichert wird nichts."""
        self.post.put(("status", "Kinder, Konten und Objekte werden aus ADDISON gelesen …"))
        try:
            fund = p.auswahl(p.namen())
        except Exception as e:  # ohne Auswahl geht es weiter, dann wird von Hand eingetippt
            bericht.schreiben("Auswahl nicht gelesen", e, p.kontext.pages, klartext=type(e).__name__ == "PortalFehler")
            self.post.put(("auswahl", m))
            return m
        m = replace(m, kinder=fund.get("kind") or m.kinder, konten=fund.get("konto") or m.konten, objekte=fund.get("objekt") or m.objekte)
        self.post.put(("auswahl", m))
        return m

    def portal_lesen(self, p, m: mandant.Mandant, ordner: Path) -> None:
        namen = p.namen()
        bericht.schritt(f"{len(namen)} Belege in der Liste")
        self.post.put(("anzahl", len(namen)))
        ki, gelesen = erkennen.Ki(), []
        for i, name in enumerate(namen, 1):
            if self.stopp.is_set():
                break
            self.post.put(("status", f"{i} von {len(namen)}: {name} wird gelesen …"))
            if Path(name).suffix.lower() in erkennen.EXCEL | erkennen.ANDERE:  # gar nicht erst herunterladen
                v = erkennen.Vorschlag(Path(name), hinweise=[erkennen.BLEIBT])
            elif namen.count(name) > 1:
                v = erkennen.Vorschlag(Path(name), hinweise=["Mehrere Belege heißen gleich, bitte in ADDISON von Hand"])
            else:
                self.post.put(("datei", None))
                try:
                    datei = p.herunterladen(name, ordner, i)
                except Exception as e:
                    bericht.schreiben("Herunterladen ging nicht", e, p.kontext.pages, klartext=type(e).__name__ == "PortalFehler")
                    v = erkennen.Vorschlag(Path(name), hinweise=[f"Nicht heruntergeladen: {str(e)[:120]}"])
                else:
                    bericht.schritt("KI liest")
                    v = erkennen.erkennen(datei, m, ki)
                    gelesen.append(datei)
                    if vorher := ablage.doppelte(gelesen).get(datei):
                        v.hinweise.append(f"Gleicher Inhalt wie {namen[int(vorher.stem) - 1]}")
            self.post.put(("vorschlag", (v, name)))
        self.ocr_fehlt = getattr(ki, "ocr_fehlt", False)

    def portal_einsortieren(self, portal, p, belege: list[tuple], m: mandant.Mandant) -> None:
        if hasattr(p, "bereitmachen"):
            p.bereitmachen()
        zeilen, vergeben, fehler, folge = [], {n.lower() for n in p.namen()}, 0, 0
        for i, (zeile, name, neu, schluessel, wer) in enumerate(belege, 1):
            if self.stopp.is_set():
                break
            self.post.put(("status", f"{i} von {len(belege)}: {neu} wird einsortiert …"))
            self.post.put(("datei", None))
            k = kategorien.NACH_SCHLUESSEL[schluessel]
            if k.je in FELD:  # „Paul Mustermann“ eingetippt, in ADDISON heißt er nur „Paul“
                moeglich = getattr(m, FELD[k.je])
                if wer not in moeglich and len(gleich := [x for x in moeglich if k.je != "objekt" and erkennen.passt(x, wer)]) == 1:
                    wer = gleich[0]
            jetzt, einmalig, nr = name, neu, 2
            while any(v.rsplit(".", 1)[0] == einmalig.lower() or v == einmalig.lower() for v in vergeben - {name.lower()}):
                einmalig, nr = f"{neu} ({nr})", nr + 1
            try:
                jetzt = p.umbenennen(name, einmalig)
                vergeben.add(jetzt.lower())
                p.verschieben(jetzt, k, wer)
                folge, ort = 0, " / ".join(kategorien.pfad(k, wer))
                self.post.put(("erledigt", zeile))
            except Exception as e:
                bericht.schreiben("Einsortieren ging nicht", e, p.kontext.pages, klartext=isinstance(e, portal.PortalFehler))
                fehler, folge = fehler + 1, folge + 1
                ort = f"FEHLER: {str(e)[:200] if isinstance(e, portal.PortalFehler) else type(e).__name__}"
                self.post.put(("misslungen", (zeile, jetzt, ort)))
            zeilen.append((name, f"{ort} / {jetzt}", ""))
            if folge >= 2:
                break
        ziel = mandant.ordner().parent / "Protokolle"
        ziel.mkdir(parents=True, exist_ok=True)
        ablage.protokoll(ziel, zeilen)
        text = f"{len(zeilen) - fehler} von {len(belege)} Belegen einsortiert, {fehler} Fehler."
        if folge >= 2:
            text += " Nach zwei Fehlern hintereinander angehalten."
        self.post.put(("portal_bereit", text))

    def einsortieren(self) -> None:
        bereit = [(z, e["portal"], e["name"], e["v"].kategorie, e["v"].wer) for z, e in self.eintraege.items()
                  if e.get("portal") and e["geprueft"] and not e.get("erledigt")]
        if not bereit or not self.portal_belege:
            messagebox.showinfo("Einsortieren", "Es ist kein geprüfter Beleg da. Gelbe Zeilen bitte erst prüfen.")
            return
        offen = sum(1 for e in self.eintraege.values() if e.get("portal") and not e["geprueft"] and not e["v"].bleibt)
        if self.probe.get():
            bereit = bereit[:1]
        if not messagebox.askyesno("Einsortieren", f"{len(bereit)} Beleg(e) {f"von „{self.m.name}“ " if self.m.name else "beim gerade geöffneten Mandanten "}in ADDISON Direkt umbenennen und verschieben?\n\n"
                                   f"{offen} ungeprüfte bleiben, wo sie sind. Im Browser muss noch derselbe Ordner offen sein. Du kannst nebenbei weiterarbeiten und Edge auch minimieren. Bitte nur in diesem ADDISON-Tab nicht klicken, solange es läuft."):
            return
        self.stopp.clear()
        self.balken.configure(value=0, maximum=len(bereit))
        self.uhr.start()
        self.schalten(True)
        self.portal_belege.put(("einsortieren", bereit))

    def schalten(self, laeuft: bool) -> None:
        self.laeuft = laeuft
        if not laeuft:
            self.uhr.stopp()
        for k in (*self.knoepfe, self.ablegen_knopf):
            k.configure(state="disabled" if laeuft else "normal")
        self.wahl.configure(state="disabled" if laeuft else "readonly")
        self.abbruch.configure(state="normal" if laeuft else "disabled")
        if laeuft:
            self.einsortieren_knopf.configure(state="disabled")
        elif self.portal_belege:
            self.einsortieren_knopf.configure(state="normal")

    def arbeiten(self, dateien: list[Path], m: mandant.Mandant) -> None:
        """Läuft im Hintergrund und spricht nur über self.post mit dem Fenster."""
        schluss = "Fertig. Gelbe Zeilen bitte prüfen, Doppelklick zum Ändern."
        try:
            ki, gleiche = erkennen.Ki(), ablage.doppelte(dateien)
            for i, datei in enumerate(dateien, 1):
                if self.stopp.is_set():
                    schluss = "Angehalten. Die Liste ist nicht vollständig."
                    break
                self.post.put(("status", f"{i} von {len(dateien)}: {datei.name} wird gelesen …"))
                self.post.put(("datei", None))
                v = erkennen.erkennen(datei, m, ki)
                if datei in gleiche:
                    v.hinweise.append(f"Gleicher Inhalt wie {gleiche[datei].name}")
                self.post.put(("vorschlag", v))
            if getattr(ki, "ocr_fehlt", False):
                schluss += OCR_HINWEIS
        except erkennen.KiFehler as e:
            schluss = f"Abgebrochen: {e}"
        except Exception as e:
            schluss = f"Abgebrochen ({type(e).__name__}): {e}"
        self.post.put(("fertig", schluss))

    def abholen(self) -> None:
        while not self.post.empty():
            art, inhalt = self.post.get()
            if art == "status":
                self.status.set(inhalt)
            elif art == "datei":
                self.uhr.neue_datei()
            elif art == "auswahl":
                self.m = inhalt
                self.bekannt.set(uebersicht(inhalt))
            elif art == "mandant":
                self.m, self.gelesen_fuer = inhalt, inhalt.name
                self.wahl.set(inhalt.name + (f" und {inhalt.ehegatte}" if inhalt.ehegatte else ""))
            elif art == "mandant_waehlen":
                self.mandant_waehlen(*inhalt)
            elif art == "anzahl":
                self.balken.configure(value=0, maximum=max(1, inhalt))
                self.uhr.start()
            elif art == "frage":
                self.status.set("Bitte im Browser anmelden und den Ordner öffnen.")
                auftraege, text = inhalt
                auftraege.put(("weiter",) if messagebox.askokcancel("ADDISON Direkt", text) else ("ende",))
            elif art == "vertrauen":
                auftraege, seite = inhalt
                auftraege.put(("ja",) if messagebox.askyesno("Anmeldung", f"Die Anmeldung läuft über diese Seite:\n\n{seite}\n\nKennst du sie von der "
                                                             "Anmeldung bei ADDISON? Nur dann Ja: Dort wird dein Passwort eingetragen.", default="no") else ("nein",))
            elif art == "portal_bereit":
                self.schalten(False)
                self.einsortieren_knopf.configure(state="normal")
                self.status.set(inhalt or "Gelesen. Gelbe Zeilen prüfen, dann „In ADDISON einsortieren“." + (OCR_HINWEIS if self.ocr_fehlt else ""))
            elif art == "portal_ende":
                self.portal_belege = None
                self.schalten(False)
                self.einsortieren_knopf.configure(state="disabled")
                self.status.set(inhalt or "Der Browser ist geschlossen.")
            elif art == "erledigt":
                self.uhr.datei_fertig()
                self.eintraege[inhalt]["erledigt"] = True
                self.zeigen(inhalt)
                self.balken.step(0.999)
            elif art == "misslungen":
                zeile, name, grund = inhalt
                self.uhr.datei_fertig(zaehlt=False)
                self.eintraege[zeile].update(portal=name, geprueft=False, hand=True)
                self.eintraege[zeile]["v"].hinweise.append(grund)
                self.zeigen(zeile)
            elif art == "vorschlag":
                inhalt, name = inhalt if isinstance(inhalt, tuple) else (inhalt, None)
                self.uhr.datei_fertig(zaehlt=not inhalt.bleibt and not any(h.startswith("Nicht heruntergeladen") for h in inhalt.hinweise))
                zeile = self.liste.insert("", "end")
                if self.abgeleitet and inhalt.text:  # gelesen wurde noch ohne den Ehegatten
                    erkennen.mensch_pruefen(inhalt, self.m)
                self.schon_beantwortet(inhalt)
                neu = ablage.dateiname(inhalt, name or "")
                self.eintraege[zeile] = {"v": inhalt, "name": neu, "geprueft": inhalt.sicher, "portal": name,
                                         "vorschlag": neu, "original": ablage.sauber(ablage.ohne_endung(name or inhalt.datei.name))}
                self.zeigen(zeile)
                self.ehegatte_ableiten()
                self.balken.step(0.999)
            else:
                self.status.set(inhalt)
                self.schalten(False)
        if self.laeuft and self.portal_belege and bericht.haengt():
            if not self.gemeldet:
                self.gemeldet = True
                bericht.schreiben("Das Programm hängt seit einigen Minuten")
                self.status.set("Es geht seit einigen Minuten nicht weiter. Der letzte Schritt steht im Fehlerbericht.")
        else:
            self.gemeldet = False
        self.zeiten.set(self.uhr.text())
        self.after(200, self.abholen)

    def mandant_waehlen(self, auftraege: queue.Queue, funde: list[dict]) -> None:
        f = ttk.Toplevel(title="Welcher Mandant ist offen?")
        f.transient(self)
        r = ttk.Frame(f, padding=14)
        r.pack(fill="both", expand=True)
        ttk.Label(r, wraplength=420, justify="left", text="Das steht oben in der ADDISON-Seite. Was davon ist der Mandant, nicht du selbst? "
                  "Das Programm merkt sich die Stelle und fragt dann nicht mehr.").pack(anchor="w", pady=(0, 10))

        def fertig(nr: int | None) -> None:
            f.destroy()
            auftraege.put(("gewaehlt", nr))

        for i, x in enumerate(funde[:8]):
            ttk.Button(r, text=x["name"] + (f" und {x['ehegatte']}" if x["ehegatte"] else ""), command=lambda i=i: fertig(i)).pack(fill="x", pady=2)
        ttk.Button(r, text="Keiner davon", command=lambda: fertig(None), bootstyle="secondary").pack(fill="x", pady=(10, 0))
        f.protocol("WM_DELETE_WINDOW", lambda: fertig(None))
        f.grab_set()

    def bericht_zeigen(self) -> None:
        if bericht.DATEI.exists():
            os.startfile(bericht.DATEI)
        else:
            messagebox.showinfo("Fehlerbericht", "Bisher ist kein Fehler aufgetreten.")

    def report_callback_exception(self, art, fehler, spur) -> None:
        """Fehler im Fenster selbst gingen sonst lautlos verloren."""
        bericht.schreiben("Fehler im Fenster", fehler)
        self.status.set("Im Programm ist ein Fehler aufgetreten. Näheres im Fehlerbericht.")

    # --- Prüfen ---

    def schon_beantwortet(self, v: erkennen.Vorschlag) -> bool:
        """Wurde für diesen Menschen in dieser Liste schon gesagt, ob er Mandant oder Ehegatte ist? Dann gilt das hier auch."""
        person = v.gelesen.get("person", "")
        if not any(h.startswith(erkennen.WESSEN) for h in v.hinweise) or not erkennen.ganzer_name(person):
            return False
        if (wer := self.personen.get(erkennen.normal(person))) is None:
            return False
        erkennen.wessen_klar(v, wer)
        return True

    def ehegatte_ableiten(self) -> None:
        """Nach jedem Beleg neu: Taucht in den Lohnbescheinigungen noch ein Name auf, gilt die Zuordnung auch rückwirkend nicht mehr."""
        ohne = replace(self.m, ehegatte="") if self.abgeleitet else self.m
        gefunden = erkennen.ehegatte_finden(ohne, [e["v"] for e in self.eintraege.values()], lambda person: self.personen.get(erkennen.normal(person)) == "")
        if gefunden == self.abgeleitet:
            return
        self.abgeleitet, self.m = gefunden, replace(ohne, ehegatte=gefunden)
        self.paar.set(f"Ehegatte laut Lohnbescheinigung: {gefunden}" if gefunden else "")
        for zeile, e in self.eintraege.items():
            if e.get("hand") or e.get("erledigt") or not e["v"].text:  # was ein Mensch entschieden hat, bleibt
                continue
            erkennen.mensch_pruefen(e["v"], self.m)
            self.schon_beantwortet(e["v"])
            e["geprueft"] = e["v"].sicher
            self.zeigen(zeile)

    def zeigen(self, zeile: str) -> None:
        e = self.eintraege[zeile]
        v = e["v"]
        if v.bleibt:
            self.liste.item(zeile, tags=("bleibt",), values=(e.get("portal") or v.datei.name, "", "", erkennen.BLEIBT))
            return
        self.liste.item(zeile, tags=() if e["geprueft"] else ("fehler",) if any(h.startswith(erkennen.FEHLER) for h in v.hinweise) else ("pruefen",), values=(
            e.get("portal") or v.datei.name, e["name"], " / ".join(ablage.zielordner(v)),
            "✓ einsortiert" if e.get("erledigt") else "" if e["geprueft"] else "; ".join(v.hinweise)))

    def ansehen(self) -> None:
        for zeile in self.liste.selection()[:1]:
            datei = self.eintraege[zeile]["v"].datei
            if datei.suffix.lower() not in erkennen.ENDUNGEN:
                messagebox.showinfo("Ansehen", "Diese Dateiart wird aus Sicherheitsgründen nicht von hier geöffnet.")
                return
            try:
                os.startfile(datei)
            except OSError as e:
                messagebox.showerror("Ansehen", str(e))

    def bestaetigen(self) -> None:
        offen = 0
        for zeile in self.liste.selection():
            if self.eintraege[zeile]["v"].bleibt:
                continue
            if ablage.zielordner(self.eintraege[zeile]["v"]) == (ablage.PRUEFEN,):
                offen += 1
                continue
            self.eintraege[zeile].update(geprueft=True, hand=True)
            self.lernen(self.eintraege[zeile]["v"])
            self.zeigen(zeile)
        if offen:
            messagebox.showinfo("Geprüft", f"Bei {offen} Datei(en) fehlt noch der Bereich oder das Konto, Kind oder Objekt. Bitte über „Ändern“ wählen.")

    @staticmethod
    def lernen(v: erkennen.Vorschlag) -> None:
        """Jeder Beleg zählt nur einmal, außer der Bereich wird noch einmal geändert."""
        if v.absender and getattr(v, "gelernt", None) != v.kategorie:
            v.gelernt = v.kategorie
            try:
                gelernt.merken(v.absender, v.art, v.ki_bereich, v.kategorie)
            except OSError:
                pass  # Lernen ist eine Zugabe, der Beleg ist trotzdem geprüft

    def aendern(self) -> None:
        if not self.liste.selection():
            return
        zeile = self.liste.selection()[0]
        e, m = self.eintraege[zeile], self.m
        if e["v"].bleibt:
            return
        v = e["v"]
        f = ttk.Toplevel(title=v.datei.name)
        f.transient(self)
        r = ttk.Frame(f, padding=14)
        r.pack(fill="both", expand=True)
        # Zur Auswahl stehen immer der Vorschlag und der Originalname, eintippen geht auch
        name = ttk.Combobox(r, width=68, values=list(dict.fromkeys(n for n in (e["name"], e["vorschlag"], e["original"]) if n)))
        name.set(e["name"])
        bereich = ttk.Combobox(r, state="readonly", values=list(NAMEN), width=68, height=20)
        wer = ttk.Combobox(r, state="readonly", width=68)
        for i, (titel, feld) in enumerate((("Neuer Name", name), ("Bereich", bereich))):
            ttk.Label(r, text=titel).grid(row=i, column=0, sticky="w", padx=(0, 10), pady=4)
            feld.grid(row=i, column=1, pady=4)
        ttk.Button(r, text="Originalname", command=lambda: name.set(e["original"]), bootstyle="secondary",
                   state="normal" if e["original"] else "disabled").grid(row=0, column=2, padx=(8, 0))
        r.columnconfigure(0, minsize=190)  # damit das Fenster beim Wechsel nicht springt
        frage, hinweis = ttk.Label(r), ttk.Label(r, wraplength=480, justify="left", bootstyle="secondary")

        def auswahl(k: kategorien.Kategorie | None) -> dict[str, str]:
            if not k or not k.je:
                return {}
            if k.je == "person":
                return {m.name or PFLICHTIG: "", m.ehegatte or EHEGATTE: "ehegatte"}
            return {n: n for n in getattr(m, FELD[k.je])}

        def gewechselt(_=None) -> None:
            k = kategorien.NACH_SCHLUESSEL.get(NAMEN.get(bereich.get(), ""))
            if not k or not k.je:  # hier gibt es nichts zu fragen
                wer.set("")
                for feld in (frage, wer, hinweis):
                    feld.grid_remove()
                return
            moeglich, frei = auswahl(k), k.je != "person"
            titel, mit, ohne = FRAGEN[k.je]
            frage.configure(text=titel)
            gelesen = v.gelesen.get(k.je, "")
            im_beleg = f"Im Beleg steht: „{gelesen}“.\n" if gelesen else "Im Beleg war dazu nichts sicher zu lesen.\n"
            hinweis.configure(text=im_beleg + ((f"{mit} Fehlt der Name, kannst du ihn auch eintippen." if frei else mit) if moeglich else ohne))
            frage.grid(row=2, column=0, sticky="w", padx=(0, 10), pady=4)
            wer.grid(row=2, column=1, pady=4)
            hinweis.grid(row=3, column=1, sticky="w")
            wer.configure(values=list(moeglich), state="normal" if frei else "readonly")
            # Nichts vorbelegen, was nur geraten wäre
            offen = not frei and any(h.startswith(erkennen.WESSEN) for h in v.hinweise) and not e["geprueft"] or frei and v.wer == "ehegatte"
            gleiche_art = (alt := kategorien.NACH_SCHLUESSEL.get(v.kategorie)) is not None and alt.je == k.je
            wer.set("" if offen or not gleiche_art else next((t for t, w in moeglich.items() if w == v.wer), v.wer if frei else ""))
            if frei and not wer.get():  # erst der Beleg, dann das Einzige, was es gibt
                wer.set((erkennen.beste(list(moeglich), gelesen) if moeglich else gelesen) or (next(iter(moeglich)) if len(moeglich) == 1 else ""))
            elif not wer.get() and (gemerkt := self.personen.get(erkennen.normal(gelesen))) is not None:
                wer.set(next(t for t, w in moeglich.items() if w == gemerkt))

        if k := kategorien.NACH_SCHLUESSEL.get(v.kategorie):
            bereich.set(lesbar(k))
        gewechselt()
        bereich.bind("<<ComboboxSelected>>", gewechselt)

        def uebernehmen() -> None:
            k = kategorien.NACH_SCHLUESSEL.get(NAMEN.get(bereich.get(), ""))
            moeglich, gehoert = auswahl(k), wer.get().strip()
            if not ablage.sauber(name.get()) or not k:
                messagebox.showinfo("Ändern", "Bitte Name und Bereich ausfüllen.", parent=f)
                return
            if ablage.nur_zahlen(name.get()) and ablage.sauber(name.get()) != e["original"]:  # den Originalnamen darf ein Mensch behalten
                messagebox.showinfo("Ändern", "Der Name darf nicht nur aus Zahlen bestehen.", parent=f)
                return
            if k.je and not gehoert:
                messagebox.showinfo("Ändern", f"Es fehlt noch: {FRAGEN[k.je][0]}\n\n{hinweis.cget('text')}", parent=f)
                return
            if k.je in FELD and gehoert not in moeglich:  # beim nächsten Beleg steht der Name zur Auswahl
                self.m = replace(self.m, **{FELD[k.je]: [*getattr(self.m, FELD[k.je]), gehoert]})
            andere = []
            if k.je == "person" and v.gelesen.get("person"):  # derselbe Name ist beim nächsten Beleg schon ausgewählt
                self.personen[erkennen.normal(v.gelesen["person"])] = moeglich[gehoert]
                andere = [z for z, x in self.eintraege.items() if z != zeile and not x["geprueft"] and self.schon_beantwortet(x["v"])]
            v.kategorie, v.wer = k.schluessel, moeglich.get(gehoert, gehoert if k.je and k.je != "person" else "")
            e.update(name=ablage.sauber(name.get()), geprueft=True, hand=True)
            self.lernen(v)
            self.zeigen(zeile)
            for z in andere:  # dieselbe Frage nicht bei jedem Beleg wieder stellen
                self.eintraege[z]["geprueft"] = self.eintraege[z]["v"].sicher
                self.zeigen(z)
            if andere:
                self.status.set(f"Auch bei {len(andere)} weiteren Belegen von „{v.gelesen['person']}“ übernommen.")
            self.ehegatte_ableiten()
            f.destroy()

        self.felder = {"name": name, "bereich": bereich, "wer": wer, "frage": frage, "hinweis": hinweis, "wechsel": gewechselt, "fertig": uebernehmen}  # für den Test
        ttk.Button(r, text="Übernehmen", command=uebernehmen).grid(row=5, column=1, sticky="e", pady=(10, 0))
        f.grab_set()

    # --- Ablegen ---

    def ablegen(self) -> None:
        if not self.eintraege:
            return
        wohin = filedialog.askdirectory(title="Zielordner für die umbenannten Kopien")
        if not wohin:
            return
        ziel, zeilen, fehler = Path(wohin) / ablage.sauber(self.gelesen_fuer), [], 0
        try:
            ziel.mkdir(parents=True, exist_ok=True)
            for e in self.eintraege.values():
                v = e["v"]
                ordner = ablage.zielordner(v) if e["geprueft"] else (ablage.PRUEFEN,)
                try:
                    ort = str(ablage.ablegen(v.datei, e["name"], ordner, ziel).relative_to(ziel))
                except OSError as f:
                    fehler += 1
                    ort = f"FEHLER: {f.strerror or f}"
                zeilen.append((v.datei.name, ort, "" if e["geprueft"] else "; ".join(v.hinweise)))
            ablage.protokoll(ziel, zeilen)
        except OSError as f:
            messagebox.showerror("Ablegen", f"Das hat nicht geklappt: {f}")
            return
        offen = sum(not e["geprueft"] and not e["v"].bleibt for e in self.eintraege.values())
        self.status.set(f"{len(zeilen) - fehler} Kopien abgelegt, davon {offen} ungeprüft unter „{ablage.PRUEFEN}“. {fehler} Fehler.")
        if fehler:
            messagebox.showwarning("Ablegen", f"{fehler} Datei(en) konnten nicht kopiert werden. Näheres steht im Protokoll.")
        os.startfile(ziel)

    def schliessen(self) -> None:
        if not self.laeuft or messagebox.askyesno("Beenden", "Das Programm arbeitet noch. Trotzdem beenden?"):
            self.stopp.set()
            if self.portal_belege:
                self.portal_belege.put(("ende",))  # schließt den Browser und löscht die Zwischendateien
                self.withdraw()
                self.nach_ende = self.after(100, self.warten_auf_browser, 50)
            else:
                self.destroy()

    def warten_auf_browser(self, rest: int) -> None:
        if self.portal_belege and rest:
            self.after(200, self.warten_auf_browser, rest - 1)
        else:
            self.destroy()


if __name__ == "__main__":
    try:
        Fenster().mainloop()
    except Exception as e:
        bericht.schreiben("Das Programm ist abgestürzt", e)
        raise
