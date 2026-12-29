// Kleine, sofort fertige Handgriffe in der Seite. Gewartet und entschieden wird im Programm.
// Rückgabe null heißt: in diesem Rahmen gibt es das nicht.
if (window.__steuerakteStand !== '1.7') {
  window.__steuerakteStand = '1.7';
  const ERLAUBT = ['Verschieben', 'Herunterladen'];  // nichts anderes wird je in einem Menü angeklickt
  // Hinweis, Menüs und im Beleghub Navigation, Ordnertitel und Belege: „Ohne Zuordnung“ ist kein Mandant
  const NICHT_KOPF = '#steuerakte-hinweis,[role=menu],[role=dialog],[data-testid=navigation-rail],[data-testid=category-header],[data-testid=after-sorting-control],[data-testid=receipt-view]';
  const ENDUNG = /\.(pdf|jpe?g|png|tiff?|bmp|webp|heic)$/i;
  const eng = t => (t || '').replace(/\s+/g, ' ').trim();
  const da = e => e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden';
  // Wie querySelectorAll, aber auch in gekapselten Bausteinen (Shadow DOM)
  const tief = (s, w = document) => {
    const aus = [];
    if (w.shadowRoot) aus.push(...tief(s, w.shadowRoot));
    for (const e of w.querySelectorAll('*')) { if (e.matches(s)) aus.push(e); if (e.shadowRoot) aus.push(...tief(s, e.shadowRoot)); }
    return aus;
  };
  const eltern = e => e.parentElement || (e.getRootNode() instanceof ShadowRoot ? e.getRootNode().host : null);
  const alle = (s, w = document) => tief(s, w).filter(da);
  const eigen = e => eng([...e.childNodes].filter(k => k.nodeType === 3).map(k => k.data).join(' '));
  const beschriftung = e => eng(e.innerText || e.value || e.getAttribute('aria-label') || e.title);
  const knoepfe = re => alle('button,[role=button],input[type=button],input[type=submit]').filter(b => re.test(beschriftung(b)) && !b.disabled && b.getAttribute('aria-disabled') !== 'true');
  const klick = e => {
    e.scrollIntoView({block: 'center'});
    const o = {bubbles: true, cancelable: true, composed: true, view: window, button: 0};
    for (const [K, n] of [[PointerEvent, 'pointerover'], [MouseEvent, 'mouseover'], [PointerEvent, 'pointerdown'], [MouseEvent, 'mousedown'], [PointerEvent, 'pointerup'], [MouseEvent, 'mouseup']])
      e.dispatchEvent(new K(n, o));
    if (e.click) e.click(); else e.dispatchEvent(new MouseEvent('click', o));
  };
  const karte = (el, sel) => {
    let c = el;
    if (tief(sel).length > 1) while (eltern(c) && tief(sel, eltern(c)).length === 1) c = eltern(c);
    else while (eltern(c) && eltern(c) !== document.body && !stuecke(c).some(x => /\p{L}{2}/u.test(x[0]) && !tief('*', el).includes(x[1]) && x[1] !== el)) c = eltern(c);
    return c;
  };
  const stuecke = c => {
    const aus = [];
    for (const e of [c, ...tief('*', c)]) {
      if (/^(SCRIPT|STYLE)$/i.test(e.tagName) || !e.getClientRects().length) continue;
      for (const k of e.childNodes) { const t = k.nodeType === 3 ? eng(k.data) : ''; if (/[\p{L}\p{N}]/u.test(t) && !/^more_(vert|horiz)$/.test(t)) aus.push([t, e]); }
    }
    return aus;
  };
  const karten = sel => tief(sel).map(p => {
    const s = stuecke(karte(p, sel)), t = s.find(x => ENDUNG.test(x[0])) || s[0];
    return t && {name: t[0], titel: t[1], punkte: p};
  }).filter(Boolean);
  const einer = (sel, name) => { const k = karten(sel).filter(x => x.name === name); return k.length === 1 ? k[0] : null; };
  // Beschriftung ohne das Symbol daneben, das bei manchen Seiten auch als Text dasteht
  const punkteMit = t => alle('*').filter(e => !e.closest('#steuerakte-hinweis') && eigen(e).replace(/\s*(…|\.{3})$/, '').toLowerCase() === t.toLowerCase());
  let vorher = new Set();  // was schon vor dem Öffnen des Menüs dastand, gehört nicht zum Menü
  const merkeVorher = () => { vorher = new Set(ERLAUBT.flatMap(punkteMit)); };
  const menuepunkt = t => {
    const fund = punkteMit(t), rolle = fund.map(e => e.closest('[role^=menuitem]')).filter(Boolean);
    return rolle.pop() || fund.filter(e => !vorher.has(e)).pop() || null;
  };
  const feld = alt => alle('input:not([type=password]):not([type=hidden]),textarea').find(e => !e.readOnly && !e.disabled && eng(e.value).replace(ENDUNG, '') === alt.replace(ENDUNG, '')) || null;
  const teil = e => {
    let s = e.tagName.toLowerCase();
    const t = e.getAttribute('data-testid'); if (t && !/\d/.test(t)) s += `[data-testid="${CSS.escape(t)}"]`;
    const r = e.getAttribute('role'); if (r) s += `[role="${CSS.escape(r)}"]`;
    for (const k of e.classList) if (!/(active|focus|hover|open|select|press|visited|ripple|highlight|current|checked|expand|upgraded|\d{3,})/i.test(k)) s += '.' + CSS.escape(k);
    return s;
  };
  // Kanzleiseite: Mandantenliste und Mappen der Digitalen Steuerakte
  const setzen = (e, wert) => {
    e.focus();
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(e, wert);
    for (const n of ['input', 'change']) e.dispatchEvent(new Event(n, {bubbles: true}));
  };
  const nummernfilter = () => { const f = alle('.k-filter-row input[type=text]'); return f.find(e => /^(Nr|Nummer|Mandantennummer)\b/i.test(e.getAttribute('aria-label') || '')) || f[0] || null; };
  const zeilenMit = nr => alle('.k-master-row').map(z => tief('*', z).find(e => da(e) && eigen(e) === nr)).filter(Boolean);
  const mappen = () => alle('[data-envelope-id] [class*="_envelopeTitle_"]');
  let gelernt = null;
  let gedrueckt = 0;
  const merken = ev => {
    if (!ev.isTrusted && !window.__steuerakteTest) return;  // nur echte Klicks des Menschen
    // Manche Menüs öffnen schon beim Drücken, dann trifft der Klick danach etwas anderes
    if (ev.type === 'pointerdown') gedrueckt = Date.now(); else if (Date.now() - gedrueckt < 2000) return;
    merkeVorher();
    const weg = ev.composedPath().filter(x => x.nodeType === 1);
    const e = weg.find(x => /^(button|a)$/i.test(x.tagName) || x.getAttribute('role') === 'button') || weg.find(x => !x.closest('svg') || x.tagName.toLowerCase() === 'svg');
    const teile = [];
    for (let x = e, i = 0; x && i < 4 && x.tagName !== 'BODY'; i++, x = x.parentElement) teile.unshift(teil(x));
    gelernt = teile.join(' > ');
  };
  for (const n of ['pointerdown', 'click']) window.addEventListener(n, merken, true);

  // Was vor dem Klick auf „Verschieben“ schon zu sehen war, gehört zur Seite und nicht zur Liste
  let schonDa = new Set();
  const schwebt = (e, merk) => {  // liegt in einem Fenster über der Seite
    if (!e || e === document.body) return false;
    if (!merk.has(e)) merk.set(e, /dialog/.test(e.getAttribute('role') || '') || e.tagName === 'DIALOG' || getComputedStyle(e).position === 'fixed' || schwebt(eltern(e), merk));
    return merk.get(e);
  };

  window.__steuerakte = {
    merke: () => { schonDa = new Set(alle('*')); return true; },
    // Manche Listen klappen erst nach einem Klick in das Auswahlfeld auf
    auswahlfeld_auf: () => {
      const f = alle('[role=combobox],[aria-haspopup=listbox],[aria-haspopup=tree]').filter(e => !schonDa.has(e) && e.getAttribute('aria-expanded') !== 'true');
      if (f.length !== 1) return null;
      klick(f[0]); return true;
    },
    // Kleiner Hinweis oben in der Seite, stört keine Klicks; leer = weg
    hinweis: text => {
      if (window !== window.top) return null;
      let h = document.getElementById('steuerakte-hinweis');
      if (!text) { if (h) h.remove(); return true; }
      if (!h) {
        h = document.createElement('div'); h.id = 'steuerakte-hinweis';
        h.style.cssText = 'position:fixed;top:8px;left:50%;transform:translateX(-50%);z-index:2147483647;max-width:80vw;padding:10px 18px;border-radius:8px;background:#1f3b57;color:#fff;font:15px/1.4 "Segoe UI",sans-serif;pointer-events:none';
        document.documentElement.append(h);
      }
      h.textContent = text;
      return true;
    },
    // Für den Fehlerbericht: nur Zahlen, Bauart und Klassen, keine Inhalte
    diagnose: sel => ({
      treffer: sel ? tief(sel).length : 0, karten: sel ? karten(sel).length : 0, gekapselt: tief('*').filter(e => e.shadowRoot).length,
      rahmen: document.querySelectorAll('iframe,frame').length,
      menue: tief('*').filter(e => /verschieb|herunterlad/i.test(eigen(e) + ' ' + (e.getAttribute('aria-label') || '') + ' ' + (e.title || ''))).slice(0, 12)
        .map(e => `${teil(e)} sichtbar=${da(e)} text=${eigen(e).length} eltern=${eltern(e) ? teil(eltern(e)) : ''}`),
    }),
    adresse: () => window === window.top ? location.href : null,
    // Kurze Texte ganz oben in der Seite: dort steht der Name des Mandanten. Belege und Menüs zählen nicht.
    kopf: sel => {
      const belege = sel ? tief(sel).map(p => karte(p, sel)) : [], aus = [];
      for (const e of alle('*', document.body)) {
        if (/^(SCRIPT|STYLE|OPTION|SELECT|INPUT|TEXTAREA)$/.test(e.tagName) || e.closest(NICHT_KOPF) || belege.some(b => b.contains(e))) continue;
        const g = e.getBoundingClientRect(), t = eng(e.innerText);
        if (g.top > 320 || g.height > 140 || t.length < 4 || t.length > 90) continue;
        const weg = [];
        for (let x = e, i = 0; x && i < 4 && x.tagName !== 'BODY'; i++, x = eltern(x)) weg.unshift(teil(x));
        aus.push({text: t, merkmal: weg.join(' > '), oben: Math.round(g.top)});
      }
      return aus.length ? aus.slice(0, 300) : null;
    },
    // Kanzleiseite: Karte der geöffneten Akte, oben der Name und darunter die Mandantennummer
    akte: () => {
      const text = (k, s) => k.map(e => eng(e.innerText)).find(Boolean) || '';
      const k = alle('.entitycard').filter(e => !e.querySelector('.entitycard'))
        .map(e => ({name: text(alle('.primaryitem', e)), nummer: text(alle('.secondaryitem', e))})).filter(x => x.name && /^\d{1,10}$/.test(x.nummer));
      return k.length === 1 ? k[0] : null;
    },
    kanzlei: () => {
      if (!document.querySelector('uif-root')) return null;
      const offen = alle('#dsa-checklist [class*="_bannerHeader_"]')[0];
      return {liste: !!nummernfilter(), mappen: mappen().map(e => eng(e.innerText)), offen: offen ? eng(offen.innerText) : ''};
    },
    zur_liste: () => {
      if (!document.querySelector('uif-root')) return null;
      const m = location.hash.match(/\?.*$/);
      location.hash = '#/PracticeManagement/clientReports/select-client/list' + (m ? m[0] : ''); return true;
    },
    liste_filtern: nr => {
      const f = nummernfilter(); if (!f || !/^\d{1,10}$/.test(nr)) return null;
      for (const s of alle('search-field input[type=search]')) if (s.value) setzen(s, '');
      setzen(f, nr); return true;
    },
    liste_treffer: nr => nummernfilter() ? {zeilen: alle('.k-master-row').length, genau: zeilenMit(nr).length} : null,
    liste_oeffnen: nr => { const z = zeilenMit(nr); if (z.length !== 1) return null; klick(z[0]); return true; },
    akte_menue: t => {
      const e = ['Übersicht', 'Digitale Steuerakte'].includes(t) && alle('.uif-tree-node-label').filter(x => eng(x.innerText) === t);
      if (!e || e.length !== 1) return null;
      klick(e[0]); return true;
    },
    mappe_oeffnen: t => { const e = mappen().filter(x => eng(x.innerText) === t); if (e.length !== 1) return null; klick(e[0]); return true; },
    karten: sel => { const k = karten(sel).map(x => x.name); return k.length ? k : null; },
    scrollen: sel => { const k = tief(sel); if (!k.length) return null; k.pop().scrollIntoView(); return true; },
    gelernt: () => { const g = gelernt; gelernt = null; return g; },
    menue_auf: (sel, name) => { const k = einer(sel, name); if (!k) return null; merkeVorher(); klick(k.punkte); return true; },
    menue_da: t => menuepunkt(t) ? true : null,
    menue_klick: t => { const e = ERLAUBT.includes(t) && menuepunkt(t); if (!e) return null; klick(e); return true; },
    titel_klick: (sel, name) => { const k = einer(sel, name); if (!k) return null; klick(k.titel); return true; },
    feld_da: alt => feld(alt) ? true : null,
    bezeichnung_klick: () => { const e = alle('*').filter(x => /^Bezeichnung\s*:?$/.test(eng(x.textContent)) && !x.children.length).pop(); if (!e) return null; klick(e); return true; },
    feld_setzen: (alt, neu) => {
      const e = feld(alt); if (!e) return null;
      const endung = (eng(e.value).match(ENDUNG) || [''])[0];
      e.focus();
      Object.getOwnPropertyDescriptor(e.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype, 'value').set.call(e, neu + endung);
      e.dispatchEvent(new Event('input', {bubbles: true}));
      e.dispatchEvent(new Event('change', {bubbles: true}));
      window.__steuerakteFeld = e;
      return true;
    },
    speichern: () => {
      const e = window.__steuerakteFeld; if (!e) return null;
      window.__steuerakteFeld = null;
      const b = knoepfe(/^(Speichern|Übernehmen|Sichern|OK)$/i).pop();
      if (b) { klick(b); return true; }
      for (const n of ['keydown', 'keypress', 'keyup']) e.dispatchEvent(new KeyboardEvent(n, {key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true, cancelable: true, composed: true}));
      e.blur();
      return true;
    },
    schliessen: () => { const b = knoepfe(/^(Schließen|Zurück|Abbrechen|close)$/i).pop(); if (!b) return null; klick(b); return true; },
    escape: () => { (document.activeElement || document.body).dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', code: 'Escape', keyCode: 27, which: 27, bubbles: true, composed: true})); return true; },
    texte: () => {
      const aus = [], merk = new Map();
      tief('[data-sa-nr]').forEach(e => e.removeAttribute('data-sa-nr'));
      for (const e of tief('*', document.body)) {
        if (e.id === 'steuerakte-hinweis') continue;
        const option = e.tagName === 'OPTION';
        if (!option && (!da(e) || /^(SCRIPT|STYLE|SELECT)$/.test(e.tagName))) continue;
        const t = eng([...e.childNodes].filter(k => k.nodeType === 3).map(k => k.data).join(' '));
        if (t) { e.setAttribute('data-sa-nr', aus.length + 1); aus.push({nr: aus.length + 1, text: t, neu: !schonDa.has(option ? e.closest('select') : e), schwebt: schwebt(e, merk)}); }
      }
      return aus.length ? aus : null;
    },
    waehlen: (nr, text) => {
      const e = tief(`[data-sa-nr="${nr}"]`)[0];
      if (!e || eng([...e.childNodes].filter(k => k.nodeType === 3).map(k => k.data).join(' ')) !== text) return null;
      if (e.tagName === 'OPTION') { const s = e.closest('select'); s.selectedIndex = e.index; s.dispatchEvent(new Event('input', {bubbles: true})); s.dispatchEvent(new Event('change', {bubbles: true})); }
      else klick(e);
      return true;
    },
    verschieben_knopf: () => { const b = knoepfe(/^Verschieben$/).filter(e => !schonDa.has(e)).pop(); if (!b) return null; klick(b); return true; },
    abbrechen: () => { const b = knoepfe(/^Abbrechen$/).pop(); if (!b) return null; klick(b); return true; },
    aufbau: () => {
      const kurz = (e) => {
        const a = {};
        for (const n of e.getAttributeNames ? e.getAttributeNames() : [])
          if (/^(id|class|role|type|name|title|draggable|tabindex|aria-.*|data-.*)$/.test(n)) a[n] = (e.getAttribute(n) || '').slice(0, 150);
        return {tag: e.tagName.toLowerCase(), a};
      };
      const eigenerText = (e) => [...e.childNodes].filter(k => k.nodeType === 3).map(k => k.data.trim()).join(' ').trim().slice(0, 150);
        const zeilen = [];
        const gehen = (e, tiefe) => {
          if (zeilen.length > 4000 || /^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE|LINK|META|HEAD)$/.test(e.tagName)) return;
          if (e.tagName.toLowerCase() === 'svg') { zeilen.push({tiefe, tag: 'svg', a: {}, text: ''}); return; }
          if (e.tagName !== 'HTML' && e.tagName !== 'BODY' && !e.getClientRects().length && !e.shadowRoot && !e.children.length) return;
          const feld = /^(INPUT|TEXTAREA|SELECT)$/.test(e.tagName) || e.isContentEditable;
          zeilen.push({tiefe, ...kurz(e), text: feld ? '' : eigenerText(e)});
          if (feld) return;
          for (const k of [...(e.shadowRoot ? e.shadowRoot.children : []), ...e.children]) gehen(k, tiefe + 1);
        };
        gehen(document.documentElement, 0);
      return zeilen;
    },
  };
}
