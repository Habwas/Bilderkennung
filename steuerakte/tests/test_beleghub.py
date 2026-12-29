"""Der Aufbau des echten Beleghubs (Mandantenansicht, 29.12.2026), mit erfundenen Namen nachgebaut."""

import pytest

pytest.importorskip("playwright")
from playwright.sync_api import sync_playwright

from steuerakte.erweiterung import ORDNER, aus_titel

SEITE = """<header><p>Max Mustermann</p><div>Beleghub</div></header><wk-receipts-hub></wk-receipts-hub><script>
document.querySelector('wk-receipts-hub').attachShadow({mode: 'open'}).innerHTML = `
  <div data-testid="navigation-rail"><nav><button>Ohne Zuordnung</button><button>Exporte Buchhaltung</button></nav></div>
  <header data-testid="category-header"><h1>Exporte Buchhaltung</h1></header>
  <div data-testid="after-sorting-control"><ul><li>Rasteransicht</li><li>Listenansicht</li></ul></div>
  <section data-testid="receipt-view"><h3>Noch nicht</h3>${[1, 2].map(i => `<div data-receipt-id="${i}"><div class="_moreActions_1"><button id="more-actions-${i}">
    <span>Weitere Optionen</span></button></div><span>Seite 1/ 1</span><span>Beleg_${i}.pdf</span><span>01.02.2024</span></div>`).join('')}</section>`;
</script>"""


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
