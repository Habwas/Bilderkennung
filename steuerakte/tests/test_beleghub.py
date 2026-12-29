"""Der Aufbau des echten Beleghubs (Mandantenansicht, 29.12.2026), mit erfundenen Namen nachgebaut."""

import re

import pytest

pytest.importorskip("playwright")
from playwright.sync_api import sync_playwright

from steuerakte import bericht
from steuerakte.erweiterung import BEKANNT, ORDNER, Erweiterung, PortalFehler, aus_titel

SEITE = """<header><p>Max Mustermann</p><div>Beleghub</div></header><wk-receipts-hub></wk-receipts-hub><script>
document.querySelector('wk-receipts-hub').attachShadow({mode: 'open'}).innerHTML = `
  <div data-testid="navigation-rail"><nav><button>Ohne Zuordnung</button><button>Exporte Buchhaltung</button></nav></div>
  <header data-testid="category-header"><h1>Exporte Buchhaltung</h1></header>
  <div data-testid="after-sorting-control"><ul><li>Rasteransicht</li><li>Listenansicht</li></ul></div>
  <section data-testid="receipt-view"><h3>Noch nicht</h3>${[1, 2].map(i => `<div data-receipt-id="${i}"><div class="_moreActions_1"><button id="more-actions-${i}">
    <span>Weitere Optionen</span></button></div><span>Seite 1/ 1</span><span>Beleg_${i}.pdf</span><span>01.02.2024</span></div>`).join('')}</section>`;
</script>"""


KANZLEI = """<h1>Fremde Kanzlei</h1><button class="entitycard"><div class="entitycard"><div class="primaryitem">Max Mustermann</div><div class="secondaryitem">10023</div></div></button>
<button class="entitycard"><div class="entitycard"><div class="primaryitem">Beispiel, Erika</div><div class="secondaryitem">Ansprechpartnerin</div></div></button>
<div class="_previewItem_1"><button aria-haspopup="menu" aria-label="Mehr"></button><input type="checkbox"><button><span>Beleg 1.pdf</span></button><div>01.02.2026</div></div>
<div class="_previewItem_1"><button aria-haspopup="menu" aria-label="Mehr"></button><input type="checkbox"><button><span>Beleg 2.xlsx</span></button><div>01.02.2026</div></div>"""


def test_kanzleiseite_mandant_und_belege():
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge")
        try:
            s = b.new_page()
            s.set_content(KANZLEI)
            s.evaluate("js => { (0, eval)(js); }", (ORDNER / "seite.js").read_text("utf-8"))
            assert s.evaluate("() => window.__steuerakte.akte()") == {"name": "Max Mustermann", "nummer": "10023"}
            assert s.evaluate("sel => window.__steuerakte.karten(sel)", BEKANNT) == ["Beleg 1.pdf", "Beleg 2.xlsx"]
        finally:
            b.close()


def test_nur_der_mandant_steht_im_kopf():
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge")
        try:
            s = b.new_page()
            s.set_content(SEITE)
            s.evaluate("js => { (0, eval)(js); }", (ORDNER / "seite.js").read_text("utf-8"))
            for punkte in ("", "div._moreActions_1 > button"):  # vor und nach dem Lernen der drei Punkte
                texte = s.evaluate("sel => window.__steuerakte.kopf(sel)", punkte)
                assert {aus_titel(t["text"]) for t in texte} - {None} == {("Max Mustermann", "")}
            assert s.evaluate("sel => window.__steuerakte.karten(sel)", punkte) == ["Beleg_1.pdf", "Beleg_2.pdf"]
        finally:
            b.close()


# Mandantenliste, Akte und Mappen der Kanzleiseite; die Liste filtert wie das Original erst kurz nach der Eingabe
APP = """<uif-root></uif-root><script>
const LEUTE = {10023: 'Max Mustermann', 100234: 'Erika Beispiel'}, u = document.querySelector('uif-root'); window.klicks = [];
const JAHRE = {10023: ['Einkommensteuer 2025', 'Einkommensteuer 2026'], 100234: ['Einkommensteuer 2026']};
function liste(f = '') {
  u.innerHTML = '<table><tr class="k-filter-row"><td><input type="text" aria-label="Nr. Filter"></td></tr>' + Object.keys(LEUTE).filter(n => n.includes(f)).map(n =>
    `<tr class="k-master-row"><td><p>${n}</p></td><td><p>${LEUTE[n]}</p></td></tr>`).join('') + '</table>';
  const i = u.querySelector('input'); i.value = f; i.oninput = () => setTimeout(liste, 300, i.value);
  u.querySelectorAll('.k-master-row').forEach(z => z.onclick = () => { location.hash = '#/x/edit-client;id=' + z.innerText.split(/\\s/)[0]; });
}
function akte(n, mitte = '') {
  u.innerHTML = `<button class="entitycard"><div class="entitycard"><div class="primaryitem">${LEUTE[n]}</div><div class="secondaryitem">${n}</div></div></button>
    <a class="uif-tree-node-label">Übersicht</a><a class="uif-tree-node-label">Digitale Steuerakte</a><div id="dsa-checklist">${mitte}</div>`;
  const [a, b] = u.querySelectorAll('a'); a.onclick = () => akte(n);
  b.onclick = () => { akte(n, JAHRE[n].map(j => `<button data-envelope-id="1"><span class="_envelopeTitle_1">${j}</span></button>`).join('') + '<button>Neue Mappe anlegen</button>');
    u.querySelectorAll('#dsa-checklist button').forEach(k => k.onclick = () => { klicks.push(k.innerText); akte(n, `<div class="_bannerHeader_1">${k.innerText}</div>`); }); };
}
window.onhashchange = () => { const m = location.hash.match(/id=(\\d+)/); m ? akte(m[1]) : liste(); };
location.hash = '#/x/edit-client;id=100234'; akte(100234);
</script>""".replace("\\\\", "\\")


class Direkt(Erweiterung):
    """Ohne Erweiterung: Die Handgriffe laufen gleich in der nachgebauten Seite."""

    def __init__(self, seite):
        self.seite, self.nummer, self.punkte, self.abbruch = seite, "", "", lambda: False

    def _auftrag(self, was, name="", werte=(), rahmen=None):
        w = self.seite.evaluate("([n, w]) => window.__steuerakte[n](...w)", [name, list(werte)]) if was == "seite" else True
        return w if was != "seite" else [] if w is None else [{"rahmen": 0, "wert": w}]


def test_mandant_nach_nummer(monkeypatch, tmp_path):
    monkeypatch.setattr(bericht, "DATEI", tmp_path / "bericht.txt")
    monkeypatch.setattr(Erweiterung._bis, "__defaults__", (3.0,))
    with sync_playwright() as p:
        b = p.chromium.launch(channel="msedge")
        try:
            s = b.new_page()
            s.route("**/*", lambda r: r.fulfill(content_type="text/html; charset=utf-8", body=APP))
            s.goto("https://nachbau.invalid/")
            s.evaluate("js => { (0, eval)(js); }", (ORDNER / "seite.js").read_text("utf-8"))
            e = Direkt(s)
            e.oeffnen("10023", "2025")  # offen ist ein anderer Mandant, dessen Nummer genauso anfängt
            assert (e._akte(), e._kanzlei()["offen"]) == ("10023", "Einkommensteuer 2025")
            e.oeffnen("10023", "2026")
            assert e._kanzlei()["offen"] == "Einkommensteuer 2026"
            with pytest.raises(PortalFehler, match="Jahr eintragen.*2025.*2026"):
                e.oeffnen("10023")
            e.oeffnen("100234")
            assert e._akte() == "100234"
            e.nummer = "10023"  # jemand öffnet währenddessen einen anderen Mandanten
            with pytest.raises(PortalFehler, match="nicht mehr der Mandant 10023"):
                e._menue("Beleg 1.pdf", "Verschieben")
            assert not [k for k in s.evaluate("klicks") if not re.fullmatch(r"Einkommensteuer 20\d\d", k)]
        finally:
            b.close()
