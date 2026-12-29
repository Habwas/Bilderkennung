"""Oberfläche: Belege lesen, Vorschläge ansehen und berichtigen, buchen."""

import ctypes
import os
import queue
import sys
import threading
import time
from datetime import date
from pathlib import Path

from buchen import protokoll

protokoll.start()
try:
    import tkinter as tk
    from tkinter import filedialog, font, messagebox, ttk

    from buchen import ablage, addison, kontieren
    from buchen.ablauf import Mandant
    from buchen.lesen import ARTEN, ERKENNUNG, Ki, tag, zahl
except Exception as e:
    protokoll.fehler("beim Start", e)
    ctypes.windll.user32.MessageBoxW(0, f"Das Programm konnte nicht starten:\n{e}\n\nBitte Buchen-Einrichten.bat noch einmal starten. Näheres steht in Protokoll.txt.", "Belege buchen", 0x10)
    sys.exit(1)

FARBEN = {"bereit": "#d9f2d9", "ansehen": "#fff3c4", "Fehler": "#f8d0d0", "ungeklärt": "#f8d0d0", "gebucht": "#e8e8e8", "Datei erstellt": "#dce8f8"}
SPALTEN = {"stand": ("Stand", 90), "datum": ("Datum", 80), "name": ("Firma", 200), "nummer": ("Belegnummer", 120), "brutto": ("Brutto", 80),
           "konto": ("Sachkonto", 190), "gegen": ("Gegenkonto", 190), "hinweis": ("Was zu tun ist", 420)}


class Fenster(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Belege buchen mit ADDISON")
        self.geometry("1380x800")
        self.state("zoomed")
        self.einst = ablage.einstellungen()
        self.mandant: Mandant | None = None
        self.v: dict | None = None
        self.post: queue.Queue = queue.Queue()
        self.arbeitet, self.halt = False, threading.Event()
        self.protocol("WM_DELETE_WINDOW", self.schliessen)
        self._oben()
        self._betrieb_zeigen()
        self.status = tk.StringVar(value="Mandantennummer eingeben und öffnen. ADDISON muss gestartet und angemeldet sein.")
        ttk.Label(self, textvariable=self.status, padding=6).pack(fill="x", side="bottom")
        self._bearbeiten()
        self._liste()  # zuletzt: Wird es eng, schrumpft die Liste und nicht das Bearbeiten
        self.after(100, self._post_lesen)
        protokoll.schritt("Fenster offen")

    # --- Aufbau ---

    def _oben(self):
        r = ttk.Frame(self, padding=8)
        r.pack(fill="x")
        self.nr, self.jahr = tk.StringVar(), tk.StringVar(value=f"{date.today():%d.%m.%Y}")
        self.bar = tk.StringVar()
        ttk.Label(r, text="Mandant").pack(side="left")
        e = ttk.Entry(r, textvariable=self.nr, width=9)
        e.pack(side="left", padx=4)
        e.bind("<Return>", lambda _: self.oeffnen())
        e.focus()
        ttk.Label(r, text="Tag im Wirtschaftsjahr").pack(side="left", padx=(8, 0))
        ttk.Entry(r, textvariable=self.jahr, width=11).pack(side="left", padx=4)
        self.knoepfe = [ttk.Button(r, text="Öffnen", command=self.oeffnen)]
        self.knoepfe[0].pack(side="left", padx=4)
        ttk.Label(r, text="Barkonto für Kassenbons").pack(side="left", padx=(16, 0))
        ttk.Entry(r, textvariable=self.bar, width=8).pack(side="left", padx=4)
        for text, was in (("Belegordner lesen …", self.lesen), ("Bereite buchen …", self.buchen)):
            k = ttk.Button(r, text=text, command=was)
            k.pack(side="left", padx=4)
            self.knoepfe.append(k)
        self.buchknopf = self.knoepfe[-1]
        self.stopp = ttk.Button(r, text="Anhalten", command=self.halt.set, state="disabled")
        self.stopp.pack(side="left", padx=4)
        ttk.Button(r, text="Einstellungen", command=self.einstellen).pack(side="right")
        ttk.Button(r, text="Protokoll", command=self.protokoll_oeffnen).pack(side="right", padx=4)
        self.betrieb = tk.Label(self, anchor="w", padx=10, pady=4)
        self.betrieb.pack(fill="x", padx=8, pady=(0, 6))

    def _betrieb_zeigen(self):
        test = ablage.nur_test(self.einst)
        self.betrieb.configure(text="TESTBETRIEB: In ADDISON wird nur gelesen, nichts geändert." if test else "ACHTUNG: „Bereite buchen“ schreibt in ADDISON."
                               if self.einst["treiber"] else "Kein Importtreiber: Es entsteht nur eine DATEV-Datei.", background="#d9f2d9" if test else "#f8d0d0")
        self.buchknopf["text"] = "Probelauf …" if test else "Bereite buchen …"

    def _liste(self):
        r = ttk.Frame(self, padding=(8, 0))
        r.pack(fill="both", expand=True)
        schrift = font.nametofont("TkDefaultFont")
        ttk.Style(self).configure("Treeview", rowheight=schrift.metrics("linespace") + 6)
        faktor = schrift.measure("0") / 6  # Breiten gelten für die normale Anzeigegröße
        self.baum = ttk.Treeview(r, columns=list(SPALTEN), show="headings", selectmode="browse")
        for s, (titel, breite) in SPALTEN.items():
            self.baum.heading(s, text=titel)
            self.baum.column(s, width=int(breite * faktor), anchor="e" if s == "brutto" else "w", stretch=s == "hinweis")
        for stand, farbe in FARBEN.items():
            self.baum.tag_configure(stand, background=farbe)
        roll = ttk.Scrollbar(r, command=self.baum.yview)
        self.baum.configure(yscrollcommand=roll.set)
        roll.pack(side="right", fill="y")
        self.baum.pack(fill="both", expand=True)
        self.baum.bind("<<TreeviewSelect>>", self._gewaehlt)
        self.baum.bind("<Double-1>", lambda _: self.beleg_oeffnen())

    def _bearbeiten(self):
        r = ttk.LabelFrame(self, text="Beleg", padding=8)
        r.pack(fill="x", padx=8, pady=8, side="bottom")
        self.f = {n: tk.StringVar() for n in ("art", "name", "nummer", "datum", "brutto", "text", "gegenkonto")}
        for i, (n, titel, breite) in enumerate((("art", "Art", 18), ("name", "Firma", 32), ("nummer", "Belegnummer", 18), ("datum", "Datum", 11), ("brutto", "Endbetrag", 11))):
            ttk.Label(r, text=titel).grid(row=0, column=i, sticky="w", padx=3)
            (ttk.Combobox(r, textvariable=self.f[n], values=ARTEN, width=breite, state="readonly") if n == "art"
             else ttk.Entry(r, textvariable=self.f[n], width=breite)).grid(row=1, column=i, sticky="w", padx=3)
        ttk.Label(r, text="Kreditor, Debitor oder Barkonto").grid(row=2, column=0, sticky="w", padx=3, pady=(6, 0))
        self.gegen = ttk.Combobox(r, textvariable=self.f["gegenkonto"], width=44)
        self.gegen.grid(row=3, column=0, columnspan=2, sticky="w", padx=3)
        ttk.Label(r, text="Buchungstext").grid(row=2, column=2, sticky="w", padx=3, pady=(6, 0))
        ttk.Entry(r, textvariable=self.f["text"], width=52).grid(row=3, column=2, columnspan=3, sticky="w", padx=3)
        z = ttk.Frame(r)
        z.grid(row=0, column=5, rowspan=5, sticky="nw", padx=(24, 0))
        for i, t in enumerate(("Brutto", "USt %", "Sachkonto")):
            ttk.Label(z, text=t).grid(row=0, column=i, sticky="w")
        self.zeilen = []
        for i in range(1, 5):
            v = [tk.StringVar() for _ in range(3)]
            ttk.Entry(z, textvariable=v[0], width=10).grid(row=i, column=0, padx=2, pady=1)
            ttk.Entry(z, textvariable=v[1], width=6).grid(row=i, column=1, padx=2)
            k = ttk.Combobox(z, textvariable=v[2], width=40)
            k.grid(row=i, column=2, padx=2)
            k.bind("<KeyRelease>", lambda e, k=k: self._suchen(e, k, "S"))
            self.zeilen.append((v, k))
        self.gegen.bind("<KeyRelease>", lambda e: self._suchen(e, self.gegen, "KDS"))
        self.meldung = tk.StringVar()
        ttk.Label(r, textvariable=self.meldung, wraplength=1300, justify="left").grid(row=5, column=0, columnspan=6, sticky="w", pady=(8, 4))
        k = ttk.Frame(r)
        k.grid(row=6, column=0, columnspan=6, sticky="w")
        for text, was in (("Beleg ansehen", self.beleg_oeffnen), ("Geprüft, übernehmen", self.uebernehmen), ("Aus der Liste nehmen", self.verwerfen),
                          ("Als gebucht vermerken", lambda: self.stand_setzen("gebucht")), ("Wieder öffnen", lambda: self.stand_setzen("offen"))):
            ttk.Button(k, text=text, command=was).pack(side="left", padx=3)

    # --- Arbeit im Hintergrund ---

    def report_callback_exception(self, art, wert, spur):
        protokoll.fehler("im Fenster", wert)
        messagebox.showerror("Fehler", f"Im Programm ist ein Fehler aufgetreten:\n{wert or art.__name__}\n\nNäheres steht im Protokoll.")

    def protokoll_oeffnen(self):
        os.startfile(protokoll.DATEI)

    def _bereit(self) -> bool:
        """Sagt, warum gerade nichts geht, statt still nichts zu tun."""
        if self.arbeitet:
            messagebox.showinfo("Bitte warten", "Es läuft noch etwas. Was, steht unten im Fenster.")
        elif not self.mandant:
            messagebox.showinfo("Mandant", "Bitte zuerst oben eine Mandantennummer eingeben und auf „Öffnen“ klicken.")
        else:
            return True
        return False

    def _los(self, tun, fertig):
        if self.arbeitet:
            return
        self.arbeitet, self.seit, self.schritt = True, time.monotonic(), "Arbeitet ..."
        self.halt.clear()
        self._knoepfe()

        def lauf():
            try:
                self.post.put(("fertig", fertig, tun(lambda t: self.post.put(("status", t)))))
            except Exception as e:
                protokoll.fehler("bei der Arbeit", e)
                self.post.put(("fehler", str(e) or type(e).__name__))
        threading.Thread(target=lauf, daemon=True).start()

    def _knoepfe(self):
        for k in self.knoepfe:
            k["state"] = "disabled" if self.arbeitet else "normal"
        self.stopp["state"] = "normal" if self.arbeitet else "disabled"

    def _post_lesen(self):
        try:
            while True:
                art, *rest = self.post.get_nowait()
                if art == "status":
                    self.schritt, self.seit = rest[0], time.monotonic()
                    continue
                self.arbeitet = False
                self._knoepfe()
                if art == "fehler":
                    self.status.set("Es hat nicht geklappt.")
                    self.zeigen()
                    messagebox.showerror("Fehler", f"{rest[0]}\n\nNäheres steht im Protokoll (Knopf oben rechts).")
                else:
                    rest[0](rest[1])
        except queue.Empty:
            pass
        finally:
            self.after(100, self._post_lesen)  # auch nach einem Fehler weitermachen
        if self.arbeitet:
            sekunden = int(time.monotonic() - self.seit)
            self.status.set(f"{self.schritt}  ({sekunden} s)" + ("  Fragt ADDISON vielleicht nach der Anmeldung? Das Fenster kann verdeckt sein."
                            if sekunden >= 30 and "ADDISON" in self.schritt else ""))

    def schliessen(self):
        if self.arbeitet and not messagebox.askyesno("Beenden", "Es läuft noch etwas. Trotzdem beenden?\nWährend des Buchens bitte warten."):
            return
        self.destroy()

    # --- Schritte ---

    def oeffnen(self):
        am = tag(self.jahr.get())
        if not self.nr.get().strip().isdigit() or not am:
            messagebox.showinfo("Angaben", "Bitte eine Mandantennummer und einen Tag wie 01.12.2026 eingeben.")
            return
        nr = int(self.nr.get())
        self.mandant = None
        self.v = None
        self.zeigen()

        def tun(melden):
            melden("Lese Konten aus ADDISON. Beim ersten Mal kann das etwas dauern ...")
            m = Mandant(nr, am)
            m.verlauf_holen()
            return m

        def fertig(m):
            self.mandant = m
            self.bar.set(m.ablage.barkonto)
            self.zeigen()
            self.status.set(f"{m.plan.daten['name']}: {len(m.plan.sach)} Sachkonten, {len(m.plan.kreditoren)} Kreditoren, "
                            f"Wirtschaftsjahr {m.plan.beginn:%d.%m.%Y} bis {m.plan.ende:%d.%m.%Y}")
        self._los(tun, fertig)

    def _barkonto(self) -> bool:
        k = self.bar.get().strip()
        if k and k not in self.mandant.plan.konten:
            messagebox.showinfo("Barkonto", f"Das Konto {k} gibt es bei diesem Mandanten nicht.")
            return False
        self.mandant.ablage.barkonto = k
        self.mandant.ablage.speichern()
        return True

    def lesen(self):
        if not self._bereit() or not self._barkonto():
            return
        ordner = filedialog.askdirectory(title="Ordner mit den Belegen dieses Mandanten")
        if not ordner:
            return
        m, einst = self.mandant, dict(self.einst)

        def fertig(probleme):
            self.zeigen()
            self.status.set(f"{getattr(m, 'neu', 0)} neue Belege gelesen. Gelbe und rote Zeilen bitte ansehen.")
            if probleme:
                messagebox.showwarning("Nicht alles ging", "\n".join(probleme[:25]))
        self._los(lambda melden: m.ordner_lesen(Path(ordner), Ki(einst["server"], einst["modell"], erkennung=einst["texterkennung"]), melden, lambda: not self.halt.is_set()), fertig)

    def buchen(self):
        if not self._bereit():
            return
        m = self.mandant
        bereit = [v for v in m.liste if m.ampel(v) == "bereit"]
        if not bereit:
            messagebox.showinfo("Buchen", "Es gibt noch keine bereiten (grünen) Belege.")
            return
        test = ablage.nur_test(self.einst)
        summe = sum(zahl(v["brutto"]) for v in bereit)
        wohin = ("Testbetrieb: Es entsteht nur eine Übersicht. In ADDISON wird nichts geändert." if test else f"Sie kommen als offener Stapel „KI …“ in ADDISON, Treiber „{self.einst['treiber']}“." if self.einst["treiber"]
                 else "Es ist noch kein Importtreiber eingestellt. Es entsteht nur eine DATEV-Datei zum Einlesen von Hand.")
        if not messagebox.askyesno("Probelauf" if test else "Buchen", f"Mandant {m.nummer} {m.plan.daten['name']}\n{len(bereit)} Belege, zusammen {summe:.2f} €\n\n{wohin}\n\nJetzt starten?"):
            return
        einst = dict(self.einst)

        def fertig(bericht):
            self.zeigen()
            self.status.set("Fertig.")
            messagebox.showinfo("Ergebnis", "\n".join(bericht) or "Nichts gebucht.")
            if test:
                if bericht and Path(bericht[-1]).is_file():
                    os.startfile(bericht[-1])
            elif not einst["treiber"] and (m.ablage.ordner / "stapel").exists():
                os.startfile(m.ablage.ordner / "stapel")
        self._los(lambda melden: m.buchen(bereit, einst, melden), fertig)

    # --- Liste und Beleg ---

    def _kontotext(self, nr: str) -> str:
        k = self.mandant.plan.konten.get(nr) if self.mandant else None
        return f"{nr} {k['name']}" if k else nr

    def zeigen(self, waehlen: str = ""):
        self.baum.delete(*self.baum.get_children())
        if not self.mandant:
            self._felder(None)
            return
        folge = ["Fehler", "ungeklärt", "ansehen", "bereit", "Datei erstellt", "gebucht"]
        zeilen = []
        for v in self.mandant.liste:
            fehler, hinweise = self.mandant.pruefen(v)
            stand = kontieren.ampel(v, fehler, hinweise)
            offen = v["stand"] == "offen"
            zeilen.append((folge.index(stand), v["datum"], v["kennung"], stand, (d := tag(v["datum"])) and f"{d:%d.%m.%Y}" or "", v,
                           "; ".join(fehler + ([] if v["geprueft"] else hinweise)) if offen else v.get("stapel", "")))
        for _, _, kennung, stand, datum, v, text in sorted(zeilen, key=lambda z: z[:3]):
            self.baum.insert("", "end", iid=kennung, tags=(stand,), values=(
                stand, datum, v["name"], v["nummer"], v["brutto"], ", ".join(dict.fromkeys(self._kontotext(z["konto"]) for z in v["zeilen"])),
                self._kontotext(v["gegenkonto"]), text))
        if waehlen and self.baum.exists(waehlen):
            self.baum.selection_set(waehlen)
            self.baum.see(waehlen)
        else:
            self._felder(None)

    def _gewaehlt(self, _=None):
        wahl = self.baum.selection()
        self._felder(self.mandant.ablage.vorschlaege.get(wahl[0]) if wahl and self.mandant else None)

    def _felder(self, v: dict | None):
        self.v = v
        for n, var in self.f.items():
            var.set("" if not v else self._kontotext(v[n]) if n == "gegenkonto" else f"{tag(v[n]):%d.%m.%Y}" if n == "datum" and v[n] else v[n])
        for i, (var, _) in enumerate(self.zeilen):
            z = v["zeilen"][i] if v and i < len(v["zeilen"]) else None
            for x, wert in zip(var, (z["betrag"], z["satz"].removesuffix(".00"), self._kontotext(z["konto"])) if z else ("", "", "")):
                x.set(wert)
        if not v:
            self.meldung.set("")
            return
        fehler, hinweise = self.mandant.pruefen(v)
        self.meldung.set("\n".join([f"✗ {t}" for t in fehler] + [f"• {t}" for t in hinweise]) + (f"\nSachkonto aus: {v['kontoquelle']}" if v["kontoquelle"] else "") + (f"\nGelesen mit: {v['quelle']}" if v.get("quelle") else ""))

    def _suchen(self, e, feld: ttk.Combobox, arten: str):
        if not self.mandant or e.keysym in ("Up", "Down", "Return", "Tab"):
            return
        worte = feld.get().lower().split()
        feld["values"] = [f"{k['nr']} {k['name']}" for k in self.mandant.plan.konten.values()
                          if k["art"] in arten and not k["gesperrt"] and all(w in f"{k['nr']} {k['name']}".lower() for w in worte)][:60]

    def beleg_oeffnen(self):
        if self.v:
            if Path(self.v["datei"]).exists():
                os.startfile(self.v["datei"])
            else:
                messagebox.showinfo("Beleg", "Die Datei liegt nicht mehr dort, wo sie gelesen wurde.")

    def uebernehmen(self):
        v, m = self.v, self.mandant
        if not self._bereit():
            return
        if not v:
            messagebox.showinfo("Beleg", "Bitte zuerst oben einen Beleg anklicken.")
            return
        if v["stand"] != "offen":
            messagebox.showinfo("Beleg", "Dieser Beleg ist schon verarbeitet. Zum Ändern erst „Wieder öffnen“.")
            return
        nummer = lambda t: t.split()[0] if t.split() else ""
        v.update({n: self.f[n].get().strip() for n in ("art", "name", "nummer", "text")})
        v["datum"] = d.isoformat() if (d := tag(self.f["datum"].get())) else ""
        v["brutto"] = str(zahl(self.f["brutto"].get()) or "0.00")
        v["gegenkonto"] = nummer(self.f["gegenkonto"].get())
        v["zeilen"] = [{"betrag": str(zahl(b.get()) or ""), "satz": str(zahl(s.get() or "0") or "0.00"), "konto": nummer(k.get())}
                       for (b, s, k), _ in self.zeilen if b.get().strip() or k.get().strip()]
        v["geprueft"] = True

        def tun(melden):
            melden("Prüfe gegen ADDISON ...")
            m.verlauf_holen()  # ein neuer Kreditor braucht seine bisherigen Buchungen für die Doppelprüfung

        def fertig(_):
            if not m.pruefen(v)[0]:
                m.lernen(v)
            m.ablage.speichern()
            self.status.set("Übernommen.")
            self.zeigen(v["kennung"])
        self._los(tun, fertig)

    def verwerfen(self):
        if self.v and not self.arbeitet and self.v["stand"] == "offen" and messagebox.askyesno("Aus der Liste nehmen", "Den Vorschlag entfernen? Die Belegdatei bleibt erhalten."):
            del self.mandant.ablage.vorschlaege[self.v["kennung"]]
            self.mandant.ablage.speichern()
            self.zeigen()

    def stand_setzen(self, stand: str):
        if not self.v or self.arbeitet or self.v["stand"] == stand:
            return
        frage = ("Steht dieser Beleg wirklich in ADDISON?" if stand == "gebucht"
                 else "Wieder öffnen heißt: Der Beleg kann noch einmal gebucht werden.\nSteht er sicher nicht in ADDISON?")
        if messagebox.askyesno("Stand ändern", frage):
            self.v["stand"] = stand
            self.mandant.ablage.speichern()
            self.zeigen(self.v["kennung"])

    def einstellen(self):
        f = tk.Toplevel(self)
        f.title("Einstellungen")
        f.transient(self)
        var = {}
        for i, (n, titel) in enumerate((("testbetrieb", "Testbetrieb (nichts in ADDISON ändern)"), ("server", "Adresse von Ollama"), ("modell", "KI-Modell"), ("texterkennung", "Scans und Fotos lesen mit"), ("treiber", "Importtreiber in ADDISON"),
                                        ("variante", "Importvariante"), ("berater", "Beraternummer in der Datei"))):
            var[n] = tk.StringVar(value=self.einst[n])
            ttk.Label(f, text=titel).grid(row=i, column=0, sticky="w", padx=8, pady=4)
            feld = ttk.Combobox(f, textvariable=var[n], width=44) if n == "treiber" else ttk.Combobox(
                f, textvariable=var[n], width=44, values=ERKENNUNG if n == "texterkennung" else ["ja", "nein"], state="readonly") if n in ("texterkennung", "testbetrieb") else ttk.Entry(f, textvariable=var[n], width=47)
            feld.grid(row=i, column=1, padx=8, pady=4)
            if n == "treiber":
                def suchen(k=feld):
                    try:
                        k["values"] = addison.treiber()
                    except addison.AddisonFehler:
                        pass
                feld["postcommand"] = lambda k=feld: None if k["values"] else suchen(k)
        ttk.Label(f, text="Ohne Importtreiber entsteht nur eine DATEV-Datei. Den richtigen Namen zuerst mit einem Testmandanten ausprobieren.",
                  wraplength=460).grid(row=9, column=0, columnspan=2, padx=8, pady=4)

        def fertig():
            werte = {n: v.get().strip() for n, v in var.items()}
            if not werte["berater"].isdigit():
                messagebox.showinfo("Einstellungen", "Die Beraternummer besteht nur aus Ziffern.", parent=f)
                return
            if ablage.nur_test(self.einst) and not ablage.nur_test(werte) and not messagebox.askyesno(
                    "Testbetrieb ausschalten", "Ohne Testbetrieb kann das Programm Buchungen in ADDISON anlegen.\nWirklich ausschalten?", default="no", parent=f):
                return
            self.einst = self.einst | werte
            ablage.einstellungen_speichern(self.einst)
            self._betrieb_zeigen()
            f.destroy()
        ttk.Button(f, text="Speichern", command=fertig).grid(row=10, column=1, sticky="e", padx=8, pady=8)


if __name__ == "__main__":
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # sonst ist die Schrift bei vergrößerter Anzeige unscharf
    except (AttributeError, OSError):
        pass
    try:
        Fenster().mainloop()
        protokoll.schritt("Beendet")
    except Exception as e:
        protokoll.fehler("Programm abgestürzt", e)
        ctypes.windll.user32.MessageBoxW(0, f"Das Programm ist abgestürzt:\n{e}\n\nNäheres steht in Protokoll.txt.", "Belege buchen", 0x10)
