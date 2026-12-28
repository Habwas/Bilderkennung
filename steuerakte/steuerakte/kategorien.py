"""Die Bereiche der Digitalen Steuerakte in ADDISON Direkt, abgeschrieben von Screenshots (28.12.2026).

Addison kürzt lange Namen in der Anzeige ab. Alles vor dem „|“ stand so auf dem Bildschirm, der Rest ist ergänzt und
muss noch mit Addison verglichen werden.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Kategorie:
    schluessel: str
    bereich: str
    punkt: str  # Unterpunkt, leer wenn (noch) keiner bekannt ist
    hilfe: str  # woran die KI den Bereich erkennt
    je: str = ""  # "person", "kind", "objekt" oder "konto": Bereich, den es je Mandant mehrfach gibt
    pruefen: bool = False  # immer von einem Menschen bestätigen lassen


def ganz(name: str) -> str:
    return name.replace("|", "")


_ARBEIT = "Nichtselbständige Arbeit"
_RENTE = "Renten und andere Leistungen"
K = Kategorie
ALLE = [
    K("persoenliche_daten", "Allgemeine Angaben", "Persönliche Daten", "Heiratsurkunde, Meldebescheinigung, Steuer-ID, Scheidung"),
    K("bankverbindung", "Allgemeine Angaben", "Bankverbindung", "nur Mitteilung der eigenen IBAN für die Steuererstattung"),
    K("progression", "Allgemeine Angaben", "Progressionseinkünfte", "Elterngeld, Arbeitslosengeld, Krankengeld, Kurzarbeitergeld, Mutterschaftsgeld"),
    K("allgemein_sonstiges", "Allgemeine Angaben", "Sonstiges", "früherer Steuerbescheid, Vorauszahlungsbescheid, Schreiben vom Finanzamt"),
    K("spenden", "Sonderausgaben", "Spenden und Mitgliedsbeiträge", "Zuwendungsbestätigung, Spende, Beitrag an gemeinnützigen Verein oder Partei"),
    K("ausbildung", "Sonderausgaben", "Berufsausbildungskosten", "Kosten der eigenen Erstausbildung oder des Erststudiums"),
    K("sonderausgaben_sonstiges", "Sonderausgaben", "Sonstiges", "Kirchensteuer, gezahlter Unterhalt an Ex-Ehegatten"),
    K("behinderung", "Außergewöhnliche Belastungen", "Behinderten-Pauschbetrag", "Schwerbehindertenausweis oder Bescheid eines Erwachsenen, Pflegegrad"),
    K("belastungen", "Außergewöhnliche Belastungen", "Weitere Aufwendungen", "Arzt, Zahnarzt, Apotheke, Brille, Klinik, Pflegeheim, Bestattung"),
    K("belastungen_sonstiges", "Außergewöhnliche Belastungen", "Sonstiges", "andere außergewöhnliche Belastungen, Unterhalt an Angehörige"),
    K("minijob", "Haushaltsnahe Aufwendungen", "Geringfügig Beschäftigung -Mi|nijob", "Haushaltshilfe als Minijob, Bescheinigung der Minijob-Zentrale"),
    K("haushaltsnah", "Haushaltsnahe Aufwendungen", "Haushaltsnahe Beschäftigung|en und Dienstleistungen", "Reinigung, Gartenpflege, Winterdienst, Umzug, Nebenkostenabrechnung des Mieters"),
    K("handwerker", "Haushaltsnahe Aufwendungen", "Handwerkerleistungen", "Rechnung von Maler, Heizung, Sanitär, Elektriker, Schornsteinfeger im selbst bewohnten Haushalt"),
    K("haushalt_sonstiges", "Haushaltsnahe Aufwendungen", "Sonstiges", "anderes rund um den eigenen Haushalt"),
    K("krankenversicherung", "Vorsorgeaufwendungen", "Inländische Kranken- und Pfle|geversicherung", "Beiträge zur Kranken- und Pflegeversicherung in Deutschland"),
    K("krankenversicherung_ausland", "Vorsorgeaufwendungen", "Ausländische Kranken- und Pfl|egeversicherung", "Beiträge zu einer Krankenversicherung im Ausland"),
    K("vorsorge", "Vorsorgeaufwendungen", "Weitere Vorsorgeaufwendungen", "Haftpflicht, Kfz-Haftpflicht, Unfall-, Lebens-, Berufsunfähigkeitsversicherung"),
    K("vorsorge_sonstiges", "Vorsorgeaufwendungen", "Sonstiges", "andere Versicherung, z. B. Hausrat oder Rechtsschutz"),
    K("altersvorsorge", "Altersvorsorge", "Förderung von Altersvorsorge|beiträgen", "eingezahlte Beiträge zu Riester oder Rürup (Basisrente), Bescheinigung nach § 92 EStG"),
    K("altersvorsorge_sonstiges", "Altersvorsorge", "Sonstiges", "anderes zur Altersvorsorge, Renteninformation"),
    K("arbeit_einnahmen", _ARBEIT, "Einnahmen", "Lohnsteuerbescheinigung, Gehaltsabrechnung, Abfindung", "person"),
    K("arbeit_fahrten", _ARBEIT, "Belege zu Fahrten zwischen W|ohnung und Arbeitsstätte", "Fahrten zur Arbeit, Jobticket, Bescheinigung über Arbeitstage", "person"),
    K("arbeit_werbungskosten", _ARBEIT, "Werbungskosten", "Fachbuch, Fortbildung, Arbeitsmittel, Computer, Gewerkschaft, Bewerbung, Homeoffice, Dienstreise", "person"),
    K("arbeit_doppelt", _ARBEIT, "Belege zur doppelten Haushal|tsführung", "Zweitwohnung am Arbeitsort", "person"),
    K("arbeit_sonstiges", _ARBEIT, "Sonstiges", "anderes zum Arbeitsverhältnis, Arbeitsvertrag", "person"),
    K("rente_gesetzlich", _RENTE, "Leibrenten / Leistungen aus g|esetzlicher Rentenversicherung", "erhaltene gesetzliche Rente, Rentenbezugsmitteilung der Deutschen Rentenversicherung", "person"),
    K("rente_privat", _RENTE, "Leibrenten aus privaten Rente|nversicherungen", "erhaltene Rente aus privater Versicherung", "person"),
    K("rente_sonstige", _RENTE, "Leibrenten aus sonstigen Vers|orgungen", "erhaltene Betriebsrente, Pensionskasse, Leistungen aus Riester", "person"),
    K("rente_werbungskosten", _RENTE, "Werbungskosten", "Rentenberatung und andere Kosten zur Rente", "person"),
    K("rente_sonstiges", _RENTE, "Sonstiges", "anderes zu erhaltenen Renten", "person"),
    K("unterhalt", "Sonstige Einkünfte", "Erhaltene Unterhaltsleistunge|n", "erhaltener Unterhalt vom Ex-Ehegatten"),
    K("unterhalt_kosten", "Sonstige Einkünfte", "Werbungskosten zu Unterhalts|leistungen", "Kosten zum erhaltenen Unterhalt"),
    # Beide Paare sind auf dem Screenshot gleich abgekürzt: welches welches ist, ist geraten.
    K("verkauf_haus", "Sonstige Einkünfte", "Private Veräußerungsgeschäft|e Grundstücke", "Verkauf von Haus, Wohnung oder Grundstück", pruefen=True),
    K("verkauf_haus_kosten", "Sonstige Einkünfte", "Werbungskosten der privaten |Veräußerungsgeschäfte Grundstücke", "Kosten beim Verkauf einer Immobilie", pruefen=True),
    K("verkauf_andere", "Sonstige Einkünfte", "Private Veräußerungsgeschäft|e andere Wirtschaftsgüter", "Verkauf von Kryptowährung, Gold, Kunst", pruefen=True),
    K("verkauf_andere_kosten", "Sonstige Einkünfte", "Werbungskosten der privaten |Veräußerungsgeschäfte andere Wirtschaftsgüter", "Kosten beim Verkauf von Kryptowährung, Gold, Kunst", pruefen=True),
    K("einkuenfte_sonstiges", "Sonstige Einkünfte", "Sonstiges", "andere private Einkünfte, die sonst nirgends passen"),
    K("beteiligungen", "Beteiligungen", "Beteiligungen", "Anteil an Personengesellschaft, geschlossener Fonds, Erbengemeinschaft"),
    K("beteiligungen_sonstiges", "Beteiligungen", "Sonstiges", "anderes zu Beteiligungen"),
    K("kind_schulgeld", "Kinder", "Schulgeld", "Schulgeld für Privatschule", "kind"),
    K("kind_betreuung", "Kinder", "Kinderbetreuung", "Kita, Kindergarten, Tagesmutter, Hort, Elternbeiträge", "kind"),
    K("kind_behinderung", "Kinder", "Körperbehinderung", "Behinderung oder Pflegegrad eines Kindes", "kind"),
    K("kind_sonstiges", "Kinder", "Sonstiges", "Kindergeld, Geburtsurkunde, Ausbildungsvertrag oder Studienbescheinigung eines Kindes", "kind"),
    K("miete_einnahmen", "Vermietung und Verpachtung", "Einnahmen", "Mandant ist Vermieter: Mietvertrag, Mieteinnahmen", "objekt"),
    K("miete_werbungskosten", "Vermietung und Verpachtung", "Werbungskosten", "vermietete Immobilie: Reparatur, Hausverwaltung, Grundsteuer, Darlehenszinsen", "objekt"),
    K("miete_anschaffung", "Vermietung und Verpachtung", "Anschaffungs-/Herstellungs|kosten", "Kauf oder Bau einer vermieteten Immobilie: Kaufvertrag, Notar, Grunderwerbsteuer", "objekt"),
    K("miete_sonstiges", "Vermietung und Verpachtung", "Sonstiges", "anderes zur vermieteten Immobilie", "objekt"),
    K("kapital_ertraege", "Kapitalvermögen", "Kapitalerträge", "Steuerbescheinigung der Bank, Zinsen, Dividenden, Erträgnisaufstellung", "konto"),
    K("kapital_sonstiges", "Kapitalvermögen", "Sonstiges", "anderes zu Konto oder Depot, Depotauszug, Verlustbescheinigung", "konto"),
    K("euer", "Anlage EÜR", "", "Selbständige oder Gewerbe: Betriebseinnahmen und Betriebsausgaben"),
    K("sachverhalte", "Sonstige Sachverhalte", "", "steuerlich wichtig, passt aber in keinen anderen Bereich"),
    K("nicht_relevant", "Nicht steuerlich relevante Belege", "", "Werbung, Einkauf für privat, AGB, Anschreiben ohne Inhalt"),
]
NACH_SCHLUESSEL = {k.schluessel: k for k in ALLE}
UNKLAR = "unklar"
EHEGATTE = {_ARBEIT: "Nichtselbständige Arbeit Ehegatte/Le|benspartner", _RENTE: "Renten und andere Leistungen Ehega|tte/Lebenspartner"}
PFLICHTIG = {_ARBEIT: "Nichtselbständige Arbeit steuerpflich|tige Person", _RENTE: "Renten und andere Leistungen stpfl. |Person"}


def pfad(k: Kategorie, wer: str = "") -> tuple[str, ...]:
    """Der Weg im Baum. wer: "ehegatte" oder "" bei Personen, sonst Name von Kind, Objekt oder Konto."""
    if k.je == "person":
        teile = ((EHEGATTE if wer == "ehegatte" else PFLICHTIG)[k.bereich], k.punkt)
    else:
        teile = (k.bereich, wer, k.punkt)
    return tuple(ganz(t) for t in teile if t)
