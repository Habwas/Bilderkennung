"""Fenster: Unterlagen eines Mandanten lesen lassen, Vorschläge prüfen, umbenannte Kopien ablegen."""

import os
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox

import ttkbootstrap as ttk

from steuerakte import ablage, erkennen, kategorien, mandant

SPALTEN = {"original": ("Original", 200), "name": ("Neuer Name", 300), "bereich": ("Bereich", 330), "hinweise": ("Bitte prüfen", 300)}


def lesbar(k: kategorien.Kategorie) -> str:
    return " / ".join(t for t in (k.bereich, kategorien.ganz(k.punkt)) if t)


NAMEN = {lesbar(k): k.schluessel for k in kategorien.ALLE}


class Fenster(ttk.Window):
    def __init__(self):
        super().__init__(title="Steuerakte sortieren", themename="flatly", size=(1200, 680), minsize=(850, 450))
        self.post: queue.Queue = queue.Queue()
        self.stopp = threading.Event()
        self.laeuft = False
        self.eintraege: dict[str, dict] = {}  # Zeile -> {"v": Vorschlag, "name": str, "geprueft": bool}

        oben = ttk.Frame(self, padding=10)
        oben.pack(fill="x")
        ttk.Label(oben, text="Mandant:").pack(side="left")
        self.wahl = ttk.Combobox(oben, state="readonly", width=30)
        self.wahl.pack(side="left", padx=6)
        self.knoepfe = [
            ttk.Button(oben, text="Neu …", command=lambda: self.mandant_fenster(mandant.Mandant())),
            ttk.Button(oben, text="Bearbeiten …", command=self.mandant_bearbeiten),
            ttk.Button(oben, text="Ordner lesen …", command=self.ordner_waehlen),
            ttk.Button(oben, text="Dateien lesen …", command=self.dateien_waehlen),
        ]
        for k in self.knoepfe:
            k.pack(side="left", padx=3)
        self.abbruch = ttk.Button(oben, text="Anhalten", command=self.stopp.set, state="disabled")
        self.abbruch.pack(side="left", padx=3)

        self.status = tk.StringVar(value="Mandant wählen oder anlegen, dann die Dateien aus ADDISON Direkt lesen lassen.")
        ttk.Label(self, textvariable=self.status, padding=(10, 0)).pack(fill="x")
        self.balken = ttk.Progressbar(self)
        self.balken.pack(fill="x", padx=10, pady=6)

        unten = ttk.Frame(self, padding=10)
        unten.pack(side="bottom", fill="x")
        ttk.Button(unten, text="Datei ansehen", command=self.ansehen).pack(side="left")
        ttk.Button(unten, text="Ändern …", command=self.aendern).pack(side="left", padx=6)
        ttk.Button(unten, text="Markierte sind geprüft", command=self.bestaetigen).pack(side="left")
        self.ablegen_knopf = ttk.Button(unten, text="Kopien ablegen …", command=self.ablegen)
        self.ablegen_knopf.pack(side="right")

        mitte = ttk.Frame(self, padding=(10, 0))
        mitte.pack(fill="both", expand=True)
        self.liste = ttk.Treeview(mitte, columns=list(SPALTEN), show="headings", selectmode="extended")
        for s, (titel, breite) in SPALTEN.items():
            self.liste.heading(s, text=titel)
            self.liste.column(s, width=breite)
        rolle = ttk.Scrollbar(mitte, command=self.liste.yview)
        self.liste.configure(yscrollcommand=rolle.set)
        rolle.pack(side="right", fill="y")
        self.liste.pack(fill="both", expand=True)
        self.liste.tag_configure("pruefen", background="#fff0c2", foreground="#000000")
        self.liste.bind("<Double-1>", lambda e: self.aendern() if self.liste.identify_row(e.y) else None)

        self.mandanten_laden()
        self.protocol("WM_DELETE_WINDOW", self.schliessen)
        self.after(200, self.abholen)

    # --- Mandanten ---

    def mandanten_laden(self, name: str = "") -> None:
        self.mandanten = {m.name: m for m in mandant.alle()}
        self.wahl.configure(values=list(self.mandanten))
        if name in self.mandanten:
            self.wahl.set(name)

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
        m = self.mandanten.get(self.wahl.get())
        if not dateien:
            return
        if not m:
            messagebox.showinfo("Mandant", "Bitte zuerst einen Mandanten wählen oder anlegen.")
            return
        if self.eintraege and not messagebox.askyesno("Neu lesen", "Die jetzige Liste wird geleert. Weiter?"):
            return
        self.liste.delete(*self.liste.get_children())
        self.eintraege.clear()
        self.gelesen_fuer = m.name
        self.stopp.clear()
        self.schalten(True)
        self.balken.configure(maximum=len(dateien), value=0)
        threading.Thread(target=self.arbeiten, args=(dateien, m), daemon=True).start()

    def schalten(self, laeuft: bool) -> None:
        self.laeuft = laeuft
        for k in (*self.knoepfe, self.ablegen_knopf):
            k.configure(state="disabled" if laeuft else "normal")
        self.wahl.configure(state="disabled" if laeuft else "readonly")
        self.abbruch.configure(state="normal" if laeuft else "disabled")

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
                v = erkennen.erkennen(datei, m, ki)
                if datei in gleiche:
                    v.hinweise.append(f"Gleicher Inhalt wie {gleiche[datei].name}")
                self.post.put(("vorschlag", v))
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
            elif art == "vorschlag":
                zeile = self.liste.insert("", "end")
                self.eintraege[zeile] = {"v": inhalt, "name": ablage.dateiname(inhalt), "geprueft": inhalt.sicher}
                self.zeigen(zeile)
                self.balken.step(0.999)
            else:
                self.status.set(inhalt)
                self.schalten(False)
        self.after(200, self.abholen)

    # --- Prüfen ---

    def zeigen(self, zeile: str) -> None:
        e = self.eintraege[zeile]
        v = e["v"]
        self.liste.item(zeile, tags=() if e["geprueft"] else ("pruefen",), values=(
            v.datei.name, e["name"], " / ".join(ablage.zielordner(v)), "" if e["geprueft"] else "; ".join(v.hinweise)))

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
            if ablage.zielordner(self.eintraege[zeile]["v"]) == (ablage.PRUEFEN,):
                offen += 1
                continue
            self.eintraege[zeile]["geprueft"] = True
            self.zeigen(zeile)
        if offen:
            messagebox.showinfo("Geprüft", f"Bei {offen} Datei(en) fehlt noch der Bereich. Bitte über „Ändern“ wählen.")

    def aendern(self) -> None:
        if not self.liste.selection():
            return
        zeile = self.liste.selection()[0]
        e, m = self.eintraege[zeile], self.mandanten[self.gelesen_fuer]
        v = e["v"]
        f = ttk.Toplevel(title=v.datei.name)
        f.transient(self)
        r = ttk.Frame(f, padding=14)
        r.pack(fill="both", expand=True)
        name = ttk.Entry(r, width=70)
        name.insert(0, e["name"])
        bereich = ttk.Combobox(r, state="readonly", values=list(NAMEN), width=68, height=20)
        wer = ttk.Combobox(r, state="readonly", width=68)
        for i, (titel, feld) in enumerate((("Neuer Name", name), ("Bereich", bereich), ("Gehört zu", wer))):
            ttk.Label(r, text=titel).grid(row=i, column=0, sticky="w", padx=(0, 10), pady=4)
            feld.grid(row=i, column=1, pady=4)

        def auswahl(k: kategorien.Kategorie | None) -> dict[str, str]:
            if not k or not k.je:
                return {}
            if k.je == "person":
                return {m.name: "", **({m.ehegatte: "ehegatte"} if m.ehegatte else {})}
            return {n: n for n in {"kind": m.kinder, "konto": m.konten, "objekt": m.objekte}[k.je]}

        def gewechselt(_=None) -> None:
            moeglich = auswahl(kategorien.NACH_SCHLUESSEL.get(NAMEN.get(bereich.get(), "")))
            wer.configure(values=list(moeglich), state="readonly" if moeglich else "disabled")
            wer.set(next((t for t, w in moeglich.items() if w == v.wer), ""))

        if k := kategorien.NACH_SCHLUESSEL.get(v.kategorie):
            bereich.set(lesbar(k))
        gewechselt()
        bereich.bind("<<ComboboxSelected>>", gewechselt)

        def uebernehmen() -> None:
            k = kategorien.NACH_SCHLUESSEL.get(NAMEN.get(bereich.get(), ""))
            moeglich = auswahl(k)
            if not k or not ablage.sauber(name.get()) or (k.je and wer.get() not in moeglich):
                messagebox.showinfo("Ändern", "Bitte Name, Bereich und „Gehört zu“ ausfüllen. Fehlt ein Kind, Konto oder Objekt, "
                                    "trag es zuerst beim Mandanten ein.", parent=f)
                return
            v.kategorie, v.wer = k.schluessel, moeglich.get(wer.get(), "")
            e.update(name=ablage.sauber(name.get()), geprueft=True)
            self.zeigen(zeile)
            f.destroy()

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
        offen = sum(not e["geprueft"] for e in self.eintraege.values())
        self.status.set(f"{len(zeilen) - fehler} Kopien abgelegt, davon {offen} ungeprüft unter „{ablage.PRUEFEN}“. {fehler} Fehler.")
        if fehler:
            messagebox.showwarning("Ablegen", f"{fehler} Datei(en) konnten nicht kopiert werden. Näheres steht im Protokoll.")
        os.startfile(ziel)

    def schliessen(self) -> None:
        if not self.laeuft or messagebox.askyesno("Beenden", "Es wird noch gelesen. Trotzdem beenden?"):
            self.destroy()


if __name__ == "__main__":
    Fenster().mainloop()
