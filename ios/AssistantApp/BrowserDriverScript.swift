// Copyright (C) 2026 Project Maintainers
// SPDX-License-Identifier: AGPL-3.0-or-later
import Foundation

/// What the app runs inside a page, so the assistant can read it and help.
///
/// All but `noPlace` runs in a world of its own: the page sees what's done to
/// it, never these words or what they keep. Each gives back a piece of JSON:
/// the page as it stands (assistant/phone_browser.py says what's in it), or
/// `why` nothing was done.
///
/// `look` marks the page and numbers what can be pressed or filled in. Every
/// later step brings that mark, and does nothing unless it's still that page,
/// at that address, and that very button says what it said then. What somebody
/// has typed or chosen is never read, and a box for a password, a card or a
/// code is never written in.
enum BrowserDriverScript {
    /// Before a page begins, in the page itself: where this phone is, it's never told.
    static let noPlace = """
    (() => { try {
      const no = (_, wrong) => { if (typeof wrong === 'function') setTimeout(() => wrong({code: 1, message: 'Not allowed', PERMISSION_DENIED: 1, POSITION_UNAVAILABLE: 2, TIMEOUT: 3}), 0) };
      const place = Object.getPrototypeOf(navigator.geolocation);
      Object.defineProperty(place, 'getCurrentPosition', {value: no});
      Object.defineProperty(place, 'watchPosition', {value: (a, b) => { no(a, b); return 0 }});
    } catch (_) {} })();
    """

    /// The page, marked afresh. Takes `mark`.
    static let look = shared + "return JSON.stringify({page: look(mark)});"

    /// Takes `mark` and `way`: down, up, top or bottom.
    static let scroll = shared + """
    let on = document.elementFromPoint(innerWidth / 2, innerHeight / 2);
    while (on && !(on.scrollHeight > on.clientHeight + 40 && /auto|scroll/.test(getComputedStyle(on).overflowY))) on = on.parentElement;
    on = on || document.scrollingElement || document.documentElement;
    const step = Math.min(innerHeight, on.clientHeight || innerHeight) * 0.85;
    const to = {down: on.scrollTop + step, up: on.scrollTop - step, top: 0, bottom: on.scrollHeight}[way];
    if (to !== undefined) on.scrollTo({top: to, behavior: 'instant'});
    await new Promise(done => setTimeout(done, 400));
    return JSON.stringify({page: look(mark)});
    """

    /// Takes `was` and `n`: brings it into view and makes it glow. The page stays as it was marked.
    static let point = shared + """
    const it = held(was, n);
    if (it.why) return JSON.stringify(it);
    dim();
    it.e.scrollIntoView({block: 'center', behavior: 'instant'});
    globalThis.assistantGlow = {e: it.e, was: it.e.getAttribute('style')};
    it.e.style.setProperty('outline', '4px solid #ff8a00', 'important');
    it.e.style.setProperty('outline-offset', '3px', 'important');
    it.e.style.setProperty('box-shadow', '0 0 0 8px rgba(255, 138, 0, .35)', 'important');
    globalThis.assistantGlow.off = setTimeout(dim, 120000);
    return JSON.stringify({did: true});
    """

    /// Takes `was` and `n`: presses it, once.
    static let press = shared + """
    const it = held(was, n);
    if (it.why) return JSON.stringify(it);
    if (asksSecrets()) return JSON.stringify({why: 'moved'});
    if (it.kind === 'box') return JSON.stringify({why: 'gone'});
    dim();
    delete globalThis.assistantPage;
    it.e.click();
    return JSON.stringify({did: true});
    """

    /// Takes `was`, `n` and `text`: writes it there in place of what's there, and presses return.
    static let type = shared + """
    const it = held(was, n), e = it.e;
    if (it.why) return JSON.stringify(it);
    if (it.kind !== 'box' || !['input', 'textarea'].includes(e.localName) || e.readOnly || isSecret(e)) return JSON.stringify({why: 'gone'});
    dim();
    delete globalThis.assistantPage;
    e.focus();
    const kind = e.localName === 'input' ? HTMLInputElement : HTMLTextAreaElement;
    Object.getOwnPropertyDescriptor(kind.prototype, 'value').set.call(e, text);
    e.dispatchEvent(new InputEvent('input', {bubbles: true, composed: true, data: text, inputType: 'insertText'}));
    e.dispatchEvent(new Event('change', {bubbles: true}));
    const key = {key: 'Enter', code: 'Enter', keyCode: 13, which: 13, bubbles: true, cancelable: true, composed: true};
    let go = e.dispatchEvent(new KeyboardEvent('keydown', key));
    go = e.dispatchEvent(new KeyboardEvent('keypress', key)) && go;
    e.dispatchEvent(new KeyboardEvent('keyup', key));
    if (go && e.form && e.isConnected) { try { e.form.requestSubmit() } catch (_) { e.form.submit() } }
    e.blur();
    return JSON.stringify({did: true});
    """

    private static let shared = #"""
    const whole = s => s.toWellFormed ? s.toWellFormed() : s.replace(/[\ud800-\udbff](?![\udc00-\udfff])|(?<![\ud800-\udbff])[\udc00-\udfff]/g, '');
    const line = (s, most = 200) => whole(String(s || '').slice(0, 5000).replace(/\s+/g, ' ').trim().slice(0, most));
    const attr = (e, name, most) => line(e.getAttribute(name), most);
    const roleOf = e => attr(e, 'role', 30).toLowerCase().split(' ')[0];
    const typeOf = e => ['input', 'button'].includes(e.localName) ? String(e.type || '').toLowerCase() : '';

    // Everything under a node, in the order it's on the page, with the insides of open shadow trees.
    function* walk(root, into = () => true) {
      const next = [root.firstChild];
      while (next.length) {
        const n = next.pop();
        if (!n) continue;
        next.push(n.nextSibling);
        yield n;
        if (n.nodeType === 1 && into(n)) next.push(n.firstChild, n.shadowRoot && n.shadowRoot.firstChild);
      }
    }

    const laid = e => { const r = e.getBoundingClientRect(); return r.width >= 1 && r.height >= 1 };
    const seen = e => {
      if (!laid(e)) return false;
      if (e.checkVisibility) return e.checkVisibility({opacityProperty: true, visibilityProperty: true, checkOpacity: true, checkVisibilityCSS: true});
      if (getComputedStyle(e).visibility !== 'visible') return false;
      for (let x = e; x; x = x.parentElement || x.getRootNode().host) if (+getComputedStyle(x).opacity === 0) return false;
      return true;
    };
    const ahead = r => r.bottom > 0;                       // not scrolled away above
    const there = h => { try { return new URL(h, document.baseURI).href } catch (_) { return '' } };

    const kindOf = e => {
      const tag = e.localName, role = roleOf(e), type = typeOf(e);
      if (tag === 'input') {
        if (type === 'hidden' || type === 'file') return '';
        if (['submit', 'button', 'reset', 'image'].includes(type)) return 'button';
        return ['checkbox', 'radio', 'range', 'color'].includes(type) ? 'choice' : 'box';
      }
      if (tag === 'select') return 'choice';
      if (tag === 'textarea') return 'box';
      if (tag === 'button' || tag === 'summary') return 'button';
      if (tag === 'a' && e.hasAttribute('href')) return /^https?:/i.test(there(e.getAttribute('href'))) ? 'link' : 'button';
      if (role === 'textbox' || role === 'searchbox' || e.isContentEditable && !(e.parentElement && e.parentElement.isContentEditable)) return 'box';
      if (['checkbox', 'radio', 'switch', 'option', 'menuitemcheckbox', 'menuitemradio', 'slider', 'combobox', 'listbox'].includes(role)) return 'choice';
      return ['button', 'tab', 'menuitem', 'link'].includes(role) ? 'button' : '';
    };

    const labels = e => {
      const by = (e.getAttribute('aria-labelledby') || '').split(/\s+/).filter(Boolean).map(i => { const l = e.getRootNode().getElementById && e.getRootNode().getElementById(i); return l ? l.textContent : '' });
      return line(by.join(' ')) || attr(e, 'aria-label') || line([...(e.labels || [])].map(l => l.innerText).join(' '));
    };

    const forms = new Map();
    const describe = (e, kind) => {
      const tag = e.localName, form = e.form || e.closest('form');
      if (form && !forms.has(form)) forms.set(form, forms.size + 1);
      const c = {kind, tag, type: typeOf(e), label: labels(e), title: attr(e, 'title'), form: form ? forms.get(form) : null,
                 role: roleOf(e) || (tag === 'a' ? 'link' : tag === 'summary' || tag === 'button' ? 'button' : '')};
      if (kind === 'box' || kind === 'choice') {
        c.placeholder = attr(e, 'placeholder');
        c.name = c.label || c.placeholder || attr(e, 'name');
        c.id = line(attr(e, 'name') + ' ' + attr(e, 'id'), 120);
        c.autocomplete = attr(e, 'autocomplete', 60);
        return c;
      }
      c.id = attr(e, 'id', 120);
      c.text = tag === 'input' ? '' : line(e.innerText) || line([...e.querySelectorAll('img[alt]')].map(i => i.alt).join(' '));
      if (tag === 'input') c.value = attr(e, 'value') || attr(e, 'alt');
      c.name = c.label || c.text || c.value || c.title;
      if (tag === 'a') c.href = whole(there(e.getAttribute('href')).slice(0, 2000));
      if (form && tag !== 'a') c.form_action = whole(there(e.getAttribute('formaction') || form.getAttribute('action') || '').slice(0, 2000));
      return c;
    };

    const FILLS = /(^|\s)(cc-|current-password|new-password|one-time-code)/i;
    const SECRET = /passw|passcode|card.?(num|no\b|holder|code)|cardn|\bcvc|\bcvv|security.?code|one.?time|\botp\b|verif\w*.?code|\bpin\b|\bssn\b|social.?sec|routing.?num|account.?num|\biban\b/i;
    const isSecret = e => typeOf(e) === 'password' || FILLS.test(e.getAttribute('autocomplete') || '')
      || SECRET.test([attr(e, 'name'), attr(e, 'id'), attr(e, 'placeholder'), labels(e)].join(' '));
    // Another site's frame, which can't be read: a payment form or a sign-in, by its address.
    const FRAME = /stripe|braintree|paypal|adyen|squareup|checkout|payment|\bpay\b|appleid|accounts\.google|log.?in|sign.?in|\bauth/i;
    const asksSecrets = (root = document) => {
      for (const e of walk(root)) {
        if (e.nodeType !== 1) continue;
        if (e.localName === 'input' && !['hidden', 'submit', 'button', 'reset', 'image', 'checkbox', 'radio'].includes(typeOf(e)) && laid(e) && isSecret(e)) return true;
        if (e.localName !== 'iframe' || !laid(e) || !seen(e)) continue;
        let inside = null;
        try { inside = e.contentDocument } catch (_) {}
        if (inside ? asksSecrets(inside) : FRAME.test(e.src || '')) return true;
      }
      return false;
    };

    const SKIPS = new Set(['script', 'style', 'noscript', 'template', 'textarea', 'select', 'option', 'svg', 'iframe', 'canvas', 'video', 'audio', 'head']);
    const words = () => {
      const skip = e => SKIPS.has(e.localName) || e.isContentEditable;
      const block = e => { while (e.parentElement && /^(inline|contents)/.test(getComputedStyle(e).display)) e = e.parentElement; return e };
      let out = '', last = null, left = 40000;
      for (const n of walk(document.body || document.documentElement, e => !skip(e))) {
        if (!left--) return {text: out, more: true};
        if (n.nodeType !== 3 || !n.data.trim()) continue;
        const e = n.parentElement || n.getRootNode().host;
        if (!e || skip(e)) continue;
        const range = document.createRange();
        range.selectNodeContents(n);
        const r = range.getBoundingClientRect();
        if (r.width < 1 || r.height < 1 || !ahead(r) || !seen(e)) continue;
        const b = block(e);
        out += (last && last !== b ? '\n' : '') + n.data.replace(/\s+/g, ' ');
        last = b;
        if (out.length > 8000) return {text: whole(out.slice(0, 8000)), more: true};
      }
      return {text: whole(out), more: false};
    };

    const dim = () => {
      const g = globalThis.assistantGlow;
      if (!g) return;
      clearTimeout(g.off);
      if (g.was === null) g.e.removeAttribute('style'); else g.e.setAttribute('style', g.was);
      delete globalThis.assistantGlow;
    };

    const look = mark => {
      const things = [], controls = [];
      let more = false;
      for (const e of walk(document.documentElement)) {
        const kind = e.nodeType === 1 ? kindOf(e) : '';
        if (!kind || e.disabled || !seen(e) || !ahead(e.getBoundingClientRect())) continue;
        if (controls.length === 80) { more = true; break }
        const c = describe(e, kind);
        things.push({e, kind, was: JSON.stringify(c)});
        controls.push({n: controls.length + 1, ...c});
      }
      globalThis.assistantPage = {mark, url: location.href, things};
      const read = words();
      return {mark, url: whole(location.href), title: line(document.title, 300), text: read.text, more: read.more || more,
              asks_secrets: asksSecrets(), controls};
    };

    const held = (mark, n) => {
      const page = globalThis.assistantPage, it = page && page.things[n - 1];
      if (!page || page.mark !== mark || page.url !== location.href) return {why: 'moved'};
      if (!it || !it.e.isConnected || it.e.disabled || !seen(it.e)) return {why: 'gone'};
      for (const t of page.things.slice(0, n - 1)) describe(t.e, t.kind);        // so its form has the same number as then
      if (JSON.stringify(describe(it.e, it.kind)) !== it.was) return {why: 'moved'};
      return it;
    };

    """#
}
