// Kleine, sofort fertige Handgriffe in der Seite. Gewartet und entschieden wird im Programm.
// Rückgabe null heißt: in diesem Rahmen gibt es das nicht.
if (!window.__steuerakte) {
  const ERLAUBT = ['Verschieben', 'Herunterladen'];  // nichts anderes wird je in einem Menü angeklickt
  const ENDUNG = /\.(pdf|jpe?g|png|tiff?|bmp|webp|heic)$/i;
  const eng = t => (t || '').replace(/\s+/g, ' ').trim();
  const da = e => e.getClientRects().length > 0 && getComputedStyle(e).visibility !== 'hidden';
  const alle = (s, w = document) => [...w.querySelectorAll(s)].filter(da);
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
    if (document.querySelectorAll(sel).length > 1) while (c.parentElement && c.parentElement.querySelectorAll(sel).length === 1) c = c.parentElement;
    else while (c.parentElement && c.parentElement !== document.body && !/\p{L}{2}/u.test([...c.children].filter(k => !k.contains(el)).map(k => k.innerText || '').join(' '))) c = c.parentElement;
    return c;
  };
  const stuecke = c => {
    const w = document.createTreeWalker(c, NodeFilter.SHOW_TEXT), aus = [];
    while (w.nextNode()) { const t = eng(w.currentNode.data); if (/[\p{L}\p{N}]/u.test(t) && t !== 'more_vert' && w.currentNode.parentElement.getClientRects().length) aus.push([t, w.currentNode.parentElement]); }
    return aus;
  };
  const karten = sel => [...document.querySelectorAll(sel)].map(p => {
    const s = stuecke(karte(p, sel)), t = s.find(x => ENDUNG.test(x[0])) || s[0];
    return t && {name: t[0], titel: t[1], punkte: p};
  }).filter(Boolean);
  const einer = (sel, name) => { const k = karten(sel).filter(x => x.name === name); return k.length === 1 ? k[0] : null; };
  const menuepunkt = t => {
    const rolle = alle('[role=menuitem]').filter(e => eng(e.innerText) === t);
    if (rolle.length) return rolle.pop();
    return alle('*').filter(e => eng(e.textContent) === t && ![...e.children].some(k => eng(k.textContent) === t)).pop() || null;
  };
  const feld = alt => alle('input:not([type=password]):not([type=hidden]),textarea').find(e => !e.readOnly && !e.disabled && eng(e.value).replace(ENDUNG, '') === alt.replace(ENDUNG, '')) || null;
  const teil = e => {
    let s = e.tagName.toLowerCase();
    const t = e.getAttribute('data-testid'); if (t && !/\d/.test(t)) s += `[data-testid="${CSS.escape(t)}"]`;
    const r = e.getAttribute('role'); if (r) s += `[role="${CSS.escape(r)}"]`;
    for (const k of e.classList) if (!/(active|focus|hover|open|select|press|visited|ripple|\d{3,})/i.test(k)) s += '.' + CSS.escape(k);
    return s;
  };
  let gelernt = null;
  window.addEventListener('click', ev => {
    if (!ev.isTrusted && !window.__steuerakteTest) return;  // nur echte Klicks des Menschen
    const weg = ev.composedPath().filter(x => x.nodeType === 1);
    const e = weg.find(x => /^(button|a)$/i.test(x.tagName) || x.getAttribute('role') === 'button') || weg.find(x => !x.closest('svg') || x.tagName.toLowerCase() === 'svg');
    const teile = [];
    for (let x = e, i = 0; x && i < 4 && x.tagName !== 'BODY'; i++, x = x.parentElement) teile.unshift(teil(x));
    gelernt = teile.join(' > ');
  }, true);

  window.__steuerakte = {
    adresse: () => window === window.top ? location.href : null,
    karten: sel => { const k = karten(sel).map(x => x.name); return k.length ? k : null; },
    scrollen: sel => { const k = [...document.querySelectorAll(sel)]; if (!k.length) return null; k.pop().scrollIntoView(); return true; },
    gelernt: () => { const g = gelernt; gelernt = null; return g; },
    menue_auf: (sel, name) => { const k = einer(sel, name); if (!k) return null; klick(k.punkte); return true; },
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
      const w = alle('[role=dialog],[role=alertdialog],dialog[open],.modal,[aria-modal=true]').pop() || document.body, aus = [];
      document.querySelectorAll('[data-sa-nr]').forEach(e => e.removeAttribute('data-sa-nr'));
      for (const e of w.querySelectorAll('*')) {
        const option = e.tagName === 'OPTION';
        if (!option && (!da(e) || /^(SCRIPT|STYLE|SELECT)$/.test(e.tagName))) continue;
        const t = eng([...e.childNodes].filter(k => k.nodeType === 3).map(k => k.data).join(' '));
        if (t) { e.setAttribute('data-sa-nr', aus.length + 1); aus.push({nr: aus.length + 1, text: t}); }
      }
      return aus.length ? aus : null;
    },
    waehlen: (nr, text) => {
      const e = document.querySelector(`[data-sa-nr="${nr}"]`);
      if (!e || eng([...e.childNodes].filter(k => k.nodeType === 3).map(k => k.data).join(' ')) !== text) return null;
      if (e.tagName === 'OPTION') { const s = e.closest('select'); s.selectedIndex = e.index; s.dispatchEvent(new Event('input', {bubbles: true})); s.dispatchEvent(new Event('change', {bubbles: true})); }
      else klick(e);
      return true;
    },
    verschieben_knopf: () => { const b = knoepfe(/^Verschieben$/).pop(); if (!b) return null; klick(b); return true; },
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
