"""Rahmen um die Zettel eines Scans: Klaus sieht sie vor dem Auslesen und kann sie verschieben, drehen, löschen und
ergänzen (Klaus, 25.12.2026). Leicht schräge Zettel bekommt die KI ungedreht, nur ohne das, was daneben liegt: das
Umrechnen beim Drehen kostet mehr, als gerade Zeilen bringen. Quer oder stark schräg liegende dreht das Programm."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

HOECHSTENS = 30  # wie auswertung.MAX_SCAN_BILDER
KLEINSTE = 0.02  # Seitenbreiten, etwa 4 mm
SCHRAEG_AB = 1.5  # Grad; darunter liest die KI gerade und schräg gleich gut
SCHRAEG_BIS = 15  # so weit sucht der Vorschlag, von Hand geht jeder Winkel
UNGEDREHT_BIS = 16  # Grad neben 0, 90, 180 oder 270: so schräg liest die KI das Original besser als ein gedrehtes Bild


class RahmenFehler(ValueError):
    pass


@dataclass(frozen=True)
class Rahmen:
    """Mitte, Breite und Höhe in Seitenbreiten (auch senkrecht), damit ein gedrehter Rahmen rechtwinklig bleibt.
    winkel: Grad im Uhrzeigersinn, wie rotate() im Browser."""
    seite: int
    x: float
    y: float
    breite: float
    hoehe: float
    winkel: float = 0.0

    def gleich(self, r: Rahmen) -> bool:
        """Unverändert, bis auf das Runden auf dem Weg durch den Browser."""
        return self.seite == r.seite and abs(self.winkel - r.winkel) < 0.01 and all(
            abs(a - b) < 1e-4 for a, b in ((self.x, r.x), (self.y, r.y), (self.breite, r.breite), (self.hoehe, r.hoehe)))


@dataclass(frozen=True)
class Auswahl:
    """Die bestätigten Rahmen und die Prüfsumme der Datei, zu der sie gehören: Scanner vergeben Namen mehrmals."""
    pruefsumme: str
    rahmen: tuple[Rahmen, ...]

    def passt(self, inhalt: bytes) -> bool:
        return self.pruefsumme == pruefsumme(inhalt)

    def auf_seite(self, i: int) -> list[Rahmen]:
        return [r for r in self.rahmen if r.seite == i]


def pruefsumme(inhalt: bytes) -> str:
    return hashlib.sha256(inhalt).hexdigest()


def lesen(text: str, seiten: dict[int, float]) -> tuple[Rahmen, ...]:
    """Was der Browser schickt. seiten: Seite → Höhe in Seitenbreiten, nur Seiten, auf denen Rahmen erlaubt sind."""
    try:
        roh = json.loads(text)
        liste = [Rahmen(int(r["seite"]), *(float(r[k]) for k in ("x", "y", "breite", "hoehe", "winkel"))) for r in roh]
    except (ValueError, TypeError, KeyError, OverflowError):
        raise RahmenFehler("Die Rahmen kamen nicht vollständig an. Bitte noch einmal versuchen.") from None
    for r in liste:
        hoch = seiten.get(r.seite)
        if hoch is None or not all(map(math.isfinite, (r.x, r.y, r.breite, r.hoehe, r.winkel))) \
                or not (0 <= r.x <= 1 and 0 <= r.y <= hoch) or not all(KLEINSTE <= x <= max(3, 1.5 * hoch) for x in (r.breite, r.hoehe)):
            raise RahmenFehler("Ein Rahmen liegt neben dem Blatt oder ist zu klein. Bitte prüfen.")
    if len(liste) > HOECHSTENS:
        raise RahmenFehler(f"Es sind höchstens {HOECHSTENS} Rahmen je Scan möglich.")
    return tuple(liste)


def als_liste(rahmen) -> list[dict]:
    return [{k: round(w, 6) if isinstance(w, float) else w for k, w in asdict(r).items()} for r in rahmen]


def ausschneiden(bild: Image.Image, r: Rahmen) -> Image.Image:
    """Der Inhalt des Rahmens. Neben dem Rahmen und neben dem Blatt ist es weiß. Gedreht wird möglichst nur um
    Vielfache von 90 Grad, das geht ohne Umrechnen."""
    w = bild.width
    weiss = 255 if bild.mode == "L" else (255, 255, 255)
    viertel = round(r.winkel / 90)
    rest = r.winkel - 90 * viertel
    c, s = math.cos(math.radians(r.winkel)), math.sin(math.radians(r.winkel))
    if abs(rest) > UNGEDREHT_BIS:
        breite, hoehe = max(1, round(r.breite * w)), max(1, round(r.hoehe * w))
        mx, my = r.x * w, r.y * w
        return bild.transform((breite, hoehe), Image.Transform.AFFINE,
                              (c, -s, mx - c * breite / 2 + s * hoehe / 2, s, c, my - s * breite / 2 - c * hoehe / 2),
                              Image.Resampling.BICUBIC, fillcolor=weiss)
    b, h = (r.hoehe, r.breite) if viertel % 2 else (r.breite, r.hoehe)
    if schraeg := abs(rest) >= 0.05:  # das Rechteck um den schrägen Rahmen
        cr, sr = math.cos(math.radians(rest)), abs(math.sin(math.radians(rest)))
        b, h = b * cr + h * sr, b * sr + h * cr
    l, o = round((r.x - b / 2) * w), round((r.y - h / 2) * w)
    ziel = Image.new(bild.mode, (max(1, round(b * w)), max(1, round(h * w))), weiss)
    ziel.paste(bild, (-l, -o))
    if schraeg:
        ecken = [((r.x + c * x - s * y) * w - l, (r.y + s * x + c * y) * w - o)
                 for x, y in ((-r.breite / 2, -r.hoehe / 2), (r.breite / 2, -r.hoehe / 2),
                              (r.breite / 2, r.hoehe / 2), (-r.breite / 2, r.hoehe / 2))]
        innen = Image.new("L", ziel.size, 0)
        ImageDraw.Draw(innen).polygon(ecken, fill=255)
        ziel = Image.composite(ziel, Image.new(bild.mode, ziel.size, weiss), innen)
    drehen = {1: Image.Transpose.ROTATE_90, 2: Image.Transpose.ROTATE_180, 3: Image.Transpose.ROTATE_270}.get(viertel % 4)
    return ziel if drehen is None else ziel.transpose(drehen)


def teile(bild: Image.Image, rahmen: list[Rahmen], hand) -> list[Image.Image]:
    """Wie auswertung.ausschnitte, nur mit den Rahmen von Klaus. hand: erkennt Notizen in farbigem Kuli."""
    bunt = bild.convert("RGB")
    grau, mm = ImageOps.autocontrast(bild.convert("L")), max(bild.size) / 297
    liste = []
    for r in rahmen:
        teil = ausschneiden(grau, r)
        teil.info["hand"] = hand(ausschneiden(bunt, r), mm)
        liste.append(teil)
    return liste


def aus_kasten(grau: Image.Image, seite: int, kasten: tuple[int, int, int, int], drehen: bool = True) -> Rahmen:
    """Ein Vorschlag aus dem Rechteck, das auswertung.ausschnitte gefunden hat, für schräge Zettel gedreht."""
    w, (l, o, r, u) = grau.width, kasten
    gerade = Rahmen(seite, (l + r) / 2 / w, (o + u) / 2 / w, (r - l) / w, (u - o) / w)
    return (_schraeg(grau, kasten, gerade) if drehen else None) or gerade


def _schraeg(grau: Image.Image, kasten: tuple[int, int, int, int], gerade: Rahmen) -> Rahmen | None:
    """Der gedrehte Rahmen, wenn die Zeilen schräg laufen. Liegen sie waagerecht, wechseln sich volle und leere
    Bildreihen am stärksten ab."""
    mm = max(grau.size) / 297
    klein = min(1.0, 3 / mm)  # 3 Punkte je Millimeter reichen
    teil = grau.crop(kasten)
    if min(teil.size) < 15 * mm:
        return None
    teil = teil.resize((max(1, round(teil.width * klein)), max(1, round(teil.height * klein))), Image.Resampling.BOX)
    umgebung = teil.filter(ImageFilter.GaussianBlur(3 * mm * klein))
    tinte = ImageChops.subtract(umgebung, teil).point(lambda x: 255 if x > 30 else 0)

    def wert(winkel: float) -> float:
        t = tinte.rotate(winkel, Image.Resampling.NEAREST, expand=True)
        reihen = [v * t.width for v in t.convert("F").resize((1, t.height), Image.Resampling.BOX).get_flattened_data()]
        return sum((a - b) ** 2 for a, b in zip(reihen, reihen[1:]))

    grob = max(range(-SCHRAEG_BIS, SCHRAEG_BIS + 1), key=wert)
    winkel = max((grob + i / 4 for i in range(-3, 4)), key=wert)
    if abs(winkel) < SCHRAEG_AB or wert(winkel) < 1.3 * wert(0):
        return None
    t = tinte.filter(ImageFilter.MedianFilter(3)).rotate(winkel, Image.Resampling.NEAREST, expand=True)
    # Staub und Scannerkanten zählen nicht, sonst reicht der schräge Rahmen in den Nachbarn hinein
    waagerecht, senkrecht = _strecke(t, True, 1.5 * mm * klein), _strecke(t, False, 1.5 * mm * klein)
    if not waagerecht or not senkrecht:
        return None
    b = (waagerecht[0], senkrecht[0], waagerecht[1], senkrecht[1])
    dx, dy = ((b[0] + b[2]) / 2 - t.width / 2) / klein, ((b[1] + b[3]) / 2 - t.height / 2) / klein
    c, s, w = math.cos(math.radians(winkel)), math.sin(math.radians(winkel)), grau.width
    rand = 6 * mm
    schraeg = Rahmen(gerade.seite, gerade.x + (dx * c - dy * s) / w, gerade.y + (dx * s + dy * c) / w,
                     ((b[2] - b[0]) / klein + rand) / w, ((b[3] - b[1]) / klein + rand) / w, float(winkel))
    daneben = grau.copy()
    daneben.paste(255, kasten)
    fremd = sum(ausschneiden(daneben, schraeg).histogram()[:128])
    return schraeg if fremd <= 2 * mm * mm else None  # sonst läse die KI etwas vom Nachbarn mit


def _strecke(tinte: Image.Image, spalten: bool, mindestens: float) -> tuple[int, int] | None:
    """Von der ersten bis zur letzten Spalte (oder Reihe), in der mindestens so viele Punkte Tinte liegen."""
    laenge, quer = tinte.size if spalten else tinte.size[::-1]
    werte = tinte.convert("F").resize((laenge, 1) if spalten else (1, laenge), Image.Resampling.BOX).get_flattened_data()
    voll = [i for i, v in enumerate(werte) if v * quer / 255 >= mindestens]
    return (voll[0], voll[-1] + 1) if voll else None
