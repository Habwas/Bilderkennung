"""Welche Ollama-Fassung ist die neueste, und gibt es neue Fassungen der gewählten Modelle? Höchstens einmal in
sieben Tagen, beim Start nachgesehen.

Das sind die einzigen Anfragen des Programms ins Internet (von Klaus so gewollt, 19. und 21.12.2026). Die eine holt
nur die Nummer der neuesten Fassung von GitHub, die andere je gewähltem Modell nur dessen Liste von Prüfsummen von
der Ollama-Registry; mitgeschickt wird nichts außer dem Modellnamen in der Adresse. Ohne Verbindung geht es einfach
mit dem alten Stand weiter.
"""

from __future__ import annotations

import json
import re
from datetime import date

import httpx

QUELLE = "https://api.github.com/repos/ollama/ollama/releases/latest"
ALLE_TAGE = 7
FASSUNG = re.compile(r"\d+(\.\d+){1,3}")


def fassung(v: str) -> tuple[int, ...]:
    return tuple(int(t) for t in v.split("."))


def _holen() -> str:
    with httpx.Client(timeout=10.0, follow_redirects=False,
                      headers={"User-Agent": "Rechnungsassistent", "Accept": "application/vnd.github+json"}) as c:
        antwort = c.get(QUELLE)
        antwort.raise_for_status()
        return str(antwort.json()["tag_name"]).removeprefix("v").split("-")[0]


def neueste(f, heute: date | None = None, holen=None) -> str | None:
    """Die neueste Ollama-Fassung, sofern bekannt. f: die Freigabe (für die gemerkte Antwort)."""
    heute = heute or date.today()
    try:
        alt = json.loads(f.daten_lesen(f.ollama_neueste) or "{}")
    except (ValueError, OSError):
        alt = {}
    if not isinstance(alt, dict):
        alt = {}
    version = alt.get("version")
    if not isinstance(version, str) or not FASSUNG.fullmatch(version):
        version = None
    try:
        geprueft = date.fromisoformat(alt.get("geprueft", ""))
    except (TypeError, ValueError):
        geprueft = None
    if geprueft and 0 <= (heute - geprueft).days < ALLE_TAGE:
        return version
    try:
        neu = (holen or _holen)()
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        return version  # keine Verbindung: beim nächsten Start wieder versuchen
    if not isinstance(neu, str) or not FASSUNG.fullmatch(neu):
        return version
    try:
        f.daten_fortschreiben(f.ollama_neueste, json.dumps({"geprueft": heute.isoformat(), "version": neu}))
    except OSError:
        pass
    return neu


# --- neue Fassungen der Modelle ------------------------------------------------

REGISTRY = "https://registry.ollama.ai/v2/{pfad}/manifests/{tag}"
# Gewichte und Bildteil: ändert sich eines davon, ist es eine neue Fassung. Vorlage und Parameter zählen nicht.
GEWICHTE = ("application/vnd.ollama.image.model", "application/vnd.ollama.image.projector")
MODELLNAME = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}(?:/[a-z0-9][a-z0-9._-]{0,63})?(?::[A-Za-z0-9][\w.-]{0,63})?")
PRUEFSUMME = re.compile(r"sha256[-:]([0-9a-f]{64})")


def modellname(modell: str) -> str:
    """„glm-ocr“ heißt bei Ollama „glm-ocr:latest“."""
    return modell if ":" in modell else modell + ":latest"


def _registry_adresse(modell: str) -> str | None:
    """Nur Modelle aus der Ollama-Registry (nicht etwa „hf.co/…“), nur mit harmlosem Namen."""
    if not MODELLNAME.fullmatch(modell) or "." in modell.split("/")[0] and "/" in modell:
        return None
    name, tag = modellname(modell).split(":", 1)
    return REGISTRY.format(pfad=name if "/" in name else f"library/{name}", tag=tag)


def _gewichte_holen(modell: str) -> list[str]:
    adresse = _registry_adresse(modell)
    if adresse is None:
        raise ValueError("kein Modell der Ollama-Registry")
    with httpx.Client(timeout=10.0, follow_redirects=False,
                      headers={"User-Agent": "Rechnungsassistent",
                               "Accept": "application/vnd.docker.distribution.manifest.v2+json"}) as c:
        antwort = c.get(adresse)
        antwort.raise_for_status()
        return sorted(m[1] for l in antwort.json()["layers"] if l.get("mediaType") in GEWICHTE
                      and (m := PRUEFSUMME.fullmatch(str(l.get("digest", "")))))


def modelle_neueste(f, modelle: list[str], heute: date | None = None, holen=None) -> dict[str, set[str]]:
    """Je Modell die Prüfsummen von Gewichten und Bildteil der neuesten Fassung in der Registry, sofern bekannt.
    f: die Freigabe (für die gemerkte Antwort). Ein Modell, das sich nicht nachsehen lässt, fehlt einfach."""
    heute, holen = heute or date.today(), holen or _gewichte_holen
    try:
        alt = json.loads(f.daten_lesen(f.modelle_neueste) or "{}")
    except (ValueError, OSError):
        alt = {}
    alt = alt if isinstance(alt, dict) else {}
    try:
        geprueft = date.fromisoformat(alt.get("geprueft", ""))
    except (TypeError, ValueError):
        geprueft = None
    gemerkt = alt.get("modelle") if isinstance(alt.get("modelle"), dict) else {}
    gemerkt = {m: set(p) for m, p in gemerkt.items() if isinstance(p, list) and p
               and all(isinstance(x, str) and re.fullmatch(r"[0-9a-f]{64}", x) for x in p)}
    gewollt = list(dict.fromkeys(modellname(m) for m in modelle if m))
    frisch = geprueft is not None and 0 <= (heute - geprueft).days < ALLE_TAGE
    if frisch and all(m in gemerkt for m in gewollt):
        return {m: gemerkt[m] for m in gewollt}
    neu = dict(gemerkt) if frisch else {}
    for m in gewollt:
        if m in neu:
            continue
        try:
            summen = holen(m)
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            continue  # keine Verbindung oder unbekannt: beim nächsten Start wieder
        if isinstance(summen, list) and summen and all(isinstance(x, str) and re.fullmatch(r"[0-9a-f]{64}", x)
                                                        for x in summen):
            neu[m] = set(summen)
    if any(m in neu for m in gewollt):
        try:
            f.daten_fortschreiben(f.modelle_neueste, json.dumps(
                {"geprueft": (geprueft if frisch else heute).isoformat(),
                 "modelle": {m: sorted(p) for m, p in neu.items()}}))
        except OSError:
            pass
    return {m: neu[m] for m in gewollt if m in neu}
