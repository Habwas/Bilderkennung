"""Bekannte Firmenzeichen im Briefkopf an ihrer Form erkennen, z. B. das rote S der Sparkasse. Ohne KI, deutlich unter einer Sekunde.

Texterkennung liest nur Buchstaben, ein Zeichen ohne Schrift geht dabei verloren. In logos.json liegt je Zeichen ein kleiner
Fingerabdruck: 24 mal 24 Felder, Seitenverhältnis und Farbton. Eigene Zeichen kommen als Bild nach %LOCALAPPDATA%\\Steuerakte\\Logos,
der Dateiname ist der Name der Firma. Im Bild soll nur das Zeichen zu sehen sein.
"""

from __future__ import annotations

import colorsys
import json
import os
from pathlib import Path

from PIL import Image, ImageChops, ImageOps

FELD = 24
BREITE = 1000  # so breit wird die Seite angesehen, ein Zeichen von 7 mm hat dann gut 30 Punkte
KLEINSTE = 26
_DATEI = Path(__file__).with_name("logos.json")


def eigene() -> Path:
    return Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Steuerakte" / "Logos"


def _tinte(bild: Image.Image) -> Image.Image:
    """255, wo etwas gedruckt ist. Zählt der dunkelste Farbkanal, ist auch Gelb kräftig genug."""
    r, g, b = bild.split()
    return ImageChops.darker(ImageChops.darker(r, g), b).point(lambda p: 255 if p < 150 else 0)


def _teile(tinte: Image.Image) -> list[tuple[int, int, int, int, int]]:
    """Zusammenhängende Flächen als (links, oben, rechts, unten, Punkte)."""
    breite, hoehe = tinte.size
    roh = tinte.tobytes()
    eltern: list[int] = []
    kasten: list[list[int]] = []

    def wurzel(i: int) -> int:
        while eltern[i] != i:
            eltern[i] = eltern[eltern[i]]
            i = eltern[i]
        return i

    vorher: list[tuple[int, int, int]] = []
    for y in range(hoehe):
        zeile, x, jetzt, j = roh[y * breite:(y + 1) * breite], 0, [], 0
        while (a := zeile.find(b"\xff", x)) >= 0:
            e = zeile.find(b"\x00", a)
            x = e = breite if e < 0 else e
            nr = len(eltern)
            eltern.append(nr)
            kasten.append([a, y, e, y + 1, e - a])
            while j < len(vorher) and vorher[j][1] < a:
                j += 1
            k = j
            while k < len(vorher) and vorher[k][0] <= e:
                p, q = wurzel(vorher[k][2]), wurzel(nr)
                if p != q:
                    eltern[q] = p
                    u, v = kasten[p], kasten[q]
                    kasten[p] = [min(u[0], v[0]), min(u[1], v[1]), max(u[2], v[2]), max(u[3], v[3]), u[4] + v[4]]
                k += 1
            jetzt.append((a, e, nr))
        vorher = jetzt
    return [tuple(kasten[i]) for i in range(len(eltern)) if eltern[i] == i and kasten[i][4] >= 12]


def _gruppen(teile: list[tuple[int, int, int, int, int]], breite: int) -> set[tuple[int, int, int, int]]:
    """Kästen, in denen ein Zeichen stehen könnte: jede größere Fläche allein und mit dem, was dicht daran liegt (Punkt über dem S)."""
    aus = set()
    for t in teile:
        if max(t[2] - t[0], t[3] - t[1]) < KLEINSTE * 0.6 or t[2] - t[0] > breite * 0.5:
            continue
        for luft in (0.0, 0.09, 0.17):
            k = list(t[:4])
            for _ in range(4):
                rand = luft * max(t[2] - t[0], t[3] - t[1])
                nah = [u for u in teile if u[0] < k[2] + rand and u[2] > k[0] - rand and u[1] < k[3] + rand and u[3] > k[1] - rand
                       and max(u[2] - u[0], u[3] - u[1]) <= 2.5 * max(t[2] - t[0], t[3] - t[1])]
                neu = [min([k[0], *(u[0] for u in nah)]), min([k[1], *(u[1] for u in nah)]), max([k[2], *(u[2] for u in nah)]), max([k[3], *(u[3] for u in nah)])]
                if neu == k:
                    break
                k = neu
            if min(k[2] - k[0], k[3] - k[1]) >= KLEINSTE * 0.7 and max(k[2] - k[0], k[3] - k[1]) >= KLEINSTE and k[2] - k[0] <= breite * 0.5:
                aus.add(tuple(k))
    return aus


def _farbton(bild: Image.Image, tinte: Image.Image) -> int | None:
    """Der häufigste Farbton in Grad, None bei Schwarzweiß."""
    klein = (min(40, bild.width), min(40, bild.height))
    rgb, da = bild.resize(klein).tobytes(), tinte.resize(klein).tobytes()
    faecher = [0.0] * 24
    bunt = alle = 0
    for i, d in enumerate(da):
        if d < 200:
            continue
        alle += 1
        h, s, v = colorsys.rgb_to_hsv(*(c / 255 for c in rgb[3 * i:3 * i + 3]))
        if s > 0.35 and v > 0.25:
            bunt += 1
            faecher[int(h * 24) % 24] += 1
    if bunt < 0.4 * max(1, alle):
        return None
    i = max(range(24), key=lambda i: faecher[i] + 0.5 * (faecher[i - 1] + faecher[(i + 1) % 24]))
    return int((i + 0.5) * 15)


def abdruck(bild: Image.Image, tinte: Image.Image | None = None) -> dict | None:
    """Fingerabdruck eines Zeichens. bild: nur das Zeichen, der Rand darf weiß sein."""
    bild = bild.convert("RGB")
    tinte = tinte or _tinte(bild)
    kasten = tinte.getbbox()
    if not kasten:
        return None
    bild, tinte = bild.crop(kasten), tinte.crop(kasten)
    form = tinte.resize((FELD, FELD), Image.Resampling.BOX).tobytes()
    return {"form": "".join(f"{p >> 4:x}" for p in form), "seiten": round(bild.width / bild.height, 3), "farbe": _farbton(bild, tinte)}


def aehnlich(a: dict, b: dict) -> float:
    """0 bis 1. Andere Farbe oder andere Proportionen heißt 0, ein Schwarzweiß-Scan darf jede Farbe haben."""
    if not 0.83 < a["seiten"] / b["seiten"] < 1.2:
        return 0.0
    if a["farbe"] is not None and b["farbe"] is not None and min((a["farbe"] - b["farbe"]) % 360, (b["farbe"] - a["farbe"]) % 360) > 30:
        return 0.0
    x, y = [int(c, 16) for c in a["form"]], [int(c, 16) for c in b["form"]]
    oben, unten = sum(map(min, x, y)), sum(map(max, x, y))
    leer_oben, leer_unten = sum(15 - max(p, q) for p, q in zip(x, y)), sum(15 - min(p, q) for p, q in zip(x, y))
    # Gedrucktes und Freies müssen passen, sonst wäre jede volle Fläche allem ähnlich
    return min(oben / max(1, unten), leer_oben / max(1, leer_unten) + 0.08)


_bekannt: dict[str, list[dict]] | None = None


def bekannte() -> dict[str, list[dict]]:
    global _bekannt
    if _bekannt is None:
        _bekannt = json.loads(_DATEI.read_text("utf-8"))
        for datei in sorted(eigene().glob("*")) if eigene().is_dir() else ():
            try:
                with Image.open(datei) as bild:
                    durchsichtig = bild.convert("RGBA")
                    weiss = Image.new("RGBA", durchsichtig.size, "white")
                    weiss.alpha_composite(durchsichtig)
                if a := abdruck(weiss):
                    _bekannt.setdefault(datei.stem.split("_")[0].strip(), []).append(a)
            except Exception:  # kein lesbares Bild
                continue
    return _bekannt


def finden(bild: Image.Image) -> str:
    """Name der Firma, deren Zeichen im Bild steht, sonst leer. Bei zwei verschiedenen Firmen auch leer."""
    bild = bild.convert("RGB")
    if bild.width > BREITE:
        bild = bild.resize((BREITE, max(1, round(bild.height * BREITE / bild.width))), Image.Resampling.LANCZOS)
    gedruckt = _tinte(bild)
    beste: dict[str, float] = {}
    for tinte in (gedruckt, ImageOps.invert(gedruckt)):  # auch weiße Zeichen auf farbigem Grund
        teile = _teile(tinte)
        if len(teile) > 6000:  # Rauschen, keine Schrift
            continue
        for kasten in _gruppen(teile, bild.width):
            a = abdruck(bild.crop(kasten), tinte.crop(kasten))
            if not a:
                continue
            for name, muster in bekannte().items():
                for m in muster:
                    wert = aehnlich(a, m)
                    if wert >= (0.72 if a["farbe"] is not None else 0.8):
                        beste[name] = max(wert, beste.get(name, 0))
    return next(iter(beste)) if len(beste) == 1 else ""
