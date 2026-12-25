"""Isolated Playwright worker for bounded external source-card captures."""

from __future__ import annotations

import base64
import importlib.metadata
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

NETWORK_NAMESPACE_WARNING = "network namespace unavailable; using the closed-loopback proxy fallback"


def _write_result(path: Path, result: dict) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(result), encoding="utf-8")
    temporary.replace(path)


def _playwright_manager():  # noqa: ANN202
    wedge_file = os.environ.get("_RUSHES_TEST_CARDS_WEDGE_START")
    if wedge_file:

        class WedgedManager:
            def start(self) -> None:
                Path(wedge_file).write_text(str(os.getpgrp() if os.name == "posix" else os.getpid()), encoding="utf-8")
                while True:
                    time.sleep(60)

            def stop(self) -> None:
                pass

        return WedgedManager()

    from playwright.sync_api import sync_playwright  # noqa: PLC0415

    return sync_playwright()


def _stop_quietly(*owners) -> None:  # noqa: ANN002
    for owner in owners:
        stop = getattr(owner, "stop", None)
        if callable(stop):
            try:
                stop()
            except Exception:  # noqa: BLE001 - cleanup follows browser failures
                pass
            return


def _close_quietly(owner) -> None:  # noqa: ANN001
    close = getattr(owner, "close", None)
    if callable(close):
        try:
            close()
        except Exception:  # noqa: BLE001 - cleanup follows browser failures
            pass


def _browser_info() -> dict:
    from .cards import browser_executable_info  # noqa: PLC0415

    test_wedge = bool(os.environ.get("_RUSHES_TEST_CARDS_WEDGE_START"))
    try:
        installed = importlib.metadata.version("playwright")
    except importlib.metadata.PackageNotFoundError:
        if not test_wedge:
            return {"playwright": "missing", "chromium_exists": False}
        installed = "test"

    info = {"playwright": installed, "chromium_exists": False}
    manager = pw = None
    try:
        manager = _playwright_manager()
        pw = manager.start()
        return info | browser_executable_info(Path(pw.chromium.executable_path))
    except Exception:  # noqa: BLE001 - an incomplete optional install is a cache input, not a crash
        return info | {"chromium_error": "browser inspection failed"}
    finally:
        _stop_quietly(pw, manager)


def _send_fetch(request) -> dict:  # noqa: ANN001
    from .cards import MAX_RESPONSE_BYTES  # noqa: PLC0415

    headers = getattr(request, "headers", {})
    if callable(headers):
        headers = headers()
    if not isinstance(headers, dict):
        raise TypeError("browser request headers are not a mapping")
    body = getattr(request, "post_data_buffer", None)
    if callable(body):
        body = body()
    if body is not None and len(body) > MAX_RESPONSE_BYTES:
        raise ValueError("browser request body exceeds the byte limit")
    request_id = _send_fetch.next_id
    _send_fetch.next_id += 1
    message = {
        "type": "fetch",
        "id": request_id,
        "url": str(request.url),
        "method": str(getattr(request, "method", "GET")),
        "headers": headers,
        "body": None if body is None else base64.b64encode(body).decode("ascii"),
    }
    sys.stdout.write(json.dumps(message, separators=(",", ":")) + "\n")
    sys.stdout.flush()
    line = sys.stdin.buffer.readline()
    if not line:
        raise RuntimeError("browser fetch service disconnected")
    response = json.loads(line)
    if not isinstance(response, dict) or response.get("type") != "fetch_response" or response.get("id") != request_id:
        raise RuntimeError("browser fetch service returned an invalid response")
    return response


_send_fetch.next_id = 0


def _guarded_goto(page, target: str, timeout_ms: int, *, page_only: bool = False) -> None:  # noqa: ANN001
    """``page_only``: a picture or a style sheet that is refused is left out, and only the page itself has to arrive."""
    from .cards import _normalize_request_url, _sanitize_response_headers  # noqa: PLC0415

    arrived: list[bool] = []
    failure: dict[str, tuple[str, str]] = {}

    def block_websocket(websocket) -> None:  # noqa: ANN001
        websocket.close()

    def note(request, kind: str, error: str) -> None:  # noqa: ANN001
        if not page_only or (request.is_navigation_request() and request.frame == page.main_frame):
            failure.setdefault("error", (kind, error))

    def guard(route, request) -> None:  # noqa: ANN001
        try:
            _normalize_request_url(str(request.url))
            if page_only and request.is_navigation_request() and request.frame == page.main_frame:
                if arrived:  # the page sends its reader on: rushes.pages follows that itself, by its own rules
                    route.abort("aborted")
                    return
                arrived.append(True)
            response = _send_fetch(request)
            if not response.get("ok"):
                error = str(response.get("error", "source card operation failed"))
                note(request, str(response.get("error_kind", "runtime")), error)
                route.abort("blockedbyclient" if response.get("error_kind") == "value" else "failed")
                return
            body_path = Path(str(response.get("body", "")))
            route.fulfill(
                status=int(response["status"]),
                headers=_sanitize_response_headers(response.get("headers", {})),
                body=body_path.read_bytes(),
            )
        except (TypeError, ValueError) as error:
            note(request, "value", str(error))
            route.abort("blockedbyclient")
        except Exception as error:  # noqa: BLE001 - Playwright exposes backend-specific failures
            note(request, "runtime", str(error))
            route.abort("failed")

    page.route("**/*", guard)
    page.route_web_socket("**/*", block_websocket)
    context = getattr(page, "context", None)
    if context is not None:
        context.route("**/*", guard)
        context.route_web_socket("**/*", block_websocket)
    try:
        page.goto(target, wait_until="domcontentloaded", timeout=timeout_ms)
    except Exception as error:
        if failure:
            kind, message = failure["error"]
            if kind == "value":
                raise ValueError(message) from None
            raise RuntimeError(message) from None
        raise RuntimeError("source card operation failed") from error
    if failure:
        kind, message = failure["error"]
        if kind == "value":
            raise ValueError(message)
        raise RuntimeError(message)


def _capture(request: dict) -> dict:
    from .cards import _BOXES_JS, safe_card_data  # noqa: PLC0415

    target = str(request["url"])
    image = Path(request["image"])
    phrase = str(request["phrase"])
    timeout_ms = int(request["timeout_ms"])
    manager = _playwright_manager()
    pw = browser = context = None
    try:
        pw = manager.start()
        browser = pw.chromium.launch(**_chromium_launch_options(timeout_ms, 9))
        context = browser.new_context(
            viewport={"width": 1920, "height": 1080},
            device_scale_factor=2,
            color_scheme="dark",
            locale="en-US",
            java_script_enabled=False,
            storage_state=None,
            service_workers="block",
        )
        context.clear_cookies()
        clear_permissions = getattr(context, "clear_permissions", None)
        if callable(clear_permissions):
            clear_permissions()
        page = context.new_page()
        page.set_default_timeout(timeout_ms)
        wedge_file = os.environ.get("_RUSHES_TEST_CARDS_WEDGE_PAGE")
        if wedge_file:
            from .cards import _descendant_processes  # noqa: PLC0415

            descendants = sorted(_descendant_processes({os.getpid()}))
            processes = []
            for pid in descendants:
                try:
                    name = (Path("/proc") / str(pid) / "comm").read_text(encoding="utf-8").strip()
                except OSError:
                    result = subprocess.run(  # noqa: S603 - fixed process-inspection command used only by a test hook
                        ["ps", "-o", "comm=", "-p", str(pid)],
                        check=False,
                        capture_output=True,
                        text=True,
                        timeout=1,
                        encoding="utf-8",
                        errors="replace",
                    )
                    name = Path(result.stdout.strip()).name
                processes.append({"pid": pid, "name": name})
            Path(wedge_file).write_text(json.dumps({"worker": os.getpid(), "descendants": processes}), encoding="utf-8")
            while True:
                time.sleep(60)
        _guarded_goto(page, target, timeout_ms)
        page.screenshot(path=str(image), full_page=True, animations="disabled", timeout=timeout_ms)
        boxes = page.evaluate(_BOXES_JS, {"phrase": phrase, "scale": 2})
        metadata = page.evaluate(
            """() => {
              const content = sels => { for (const s of sels) { const e = document.querySelector(s); if (e && e.content) return e.content; } return ''; };
              return {
                title: content(['meta[property="og:title"]', 'meta[name="title"]']) || document.title || '',
                publisher: content(['meta[property="og:site_name"]', 'meta[name="publisher"]', 'meta[name="application-name"]']),
                date: content(['meta[property="article:published_time"]', 'meta[name="date"]', 'meta[name="publication_date"]'])
              };
            }"""
        )
        return {"boxes": boxes, "metadata": safe_card_data(metadata)}
    finally:
        _close_quietly(context)
        _close_quietly(browser)
        _stop_quietly(pw, manager)


# What a page shows of a cookie or consent notice: a box over the page, one that stays at an edge, or one named like a
# notice, whose words speak of using cookies or of consent, with a button to accept or refuse, and that holds none of the
# page's own text. It is taken off the picture, and with it an empty layer that covers the page; nothing in it is pressed, so
# nothing is accepted. A box that may be the page itself stays: one with its main heading, with most of its text, or with
# nothing else beside it. ``left``: something that looks like a notice is still there, and the person is told so.
_NOTICE_JS = r"""
() => {
  const cookie = 'cookie|kaker|kakor|kapsler|ciastecz|eväste|çerez|süti|クッキー|쿠키|куки|печив';
  const agreed = 'consent|gdpr|dsgvo|einwillig|rgpd';
  // consent alone is no cookie notice: a study, a boat trip and a form for parents ask for it too
  const named_ = new RegExp(cookie, 'i'), asked = new RegExp(agreed, 'i');
  const says = text => named_.test(text) || (asked.test(text) && /tracking|partner|advertis|personal data|personenbezogen|données/i.test(text));
  const about = new RegExp(`${cookie}|consent|privacy|datenschutz|gdpr|partner|personal data`, 'i');
  const names = /cookie|consent|gdpr|cmp-|privacy-(banner|notice)/i;
  // "has-cookie-banner" on a page says that there is one, not that this is it
  const named = e => names.test((e.id + ' ' + (e.getAttribute('class') || '')).replace(/(^|\s)(has|with|show|no|is)-\S+/gi, ' '));
  // in the page's own flow a name has to say what it is: "cookie-banner", not "cookie-tips" or "consent-form"
  const what = 'cookies?|consent|gdpr|cmp|privacy', kind = 'banner|bar|notice|popup|modal|overlay|layer|message|wall|dialog';
  const called = e => new RegExp(`(${what})[-_ ]?(consent[-_ ]?)?(${kind})(?![a-z])|(${kind})[-_ ]?(${what})(?![a-z])`, 'i')
    .test((e.id + ' ' + (e.getAttribute('class') || '')).replace(/(^|\s)(has|with|show|no|is)-\S+/gi, ' '));
  // it has to speak of using them: a shop and a list of recipes name cookies too
  const plain = /(us(e|es|ed|ing)|stor(e|es|ing)|sets?|plac(e|es|ing)|policy|third.party|necessary|essential|non-essential|verwende\w*|nutze\w*|utilis\w*|utiliz\w*|usa\w*|usiamo)\W+(\w+\W+){0,3}cookies?\b|cookies?\W+(\w+\W+){0,3}(policy|settings|preferences|to improve|to analy|to personal|help us|from)|consent|gdpr|dsgvo|einwillig|rgpd/i;
  const uses = 'gebruik|plaats|bruker|benytter|bruger|anvend|använd|używa|korzyst|stosuj|käytä|käyttä|použív|utiliz|usamos|usiamo|kullan|haszn|folosi|использ|использу|використ|使用|利用|사용';
  const other = new RegExp(`(${uses})[^.!?。]{0,60}(${cookie})|(${cookie})[^.!?。]{0,60}(${uses})`, 'i');
  const strong = new RegExp('\\b(accept|agree|allow|reject|decline|refuse|deny|consent)\\b|akzeptier|annehm|zustimm|ablehn|accepter|refuser|aceptar|rechazar|accetta|rifiuta'
    + '|accepteren|accepteer|akkoord|toestaan|weiger|godta|aksepter|avvis|tillat|tillad|afvis|godkänn|acceptera|avvisa|neka'
    + '|akceptuj|zgadzam|zgoda|odrzuć|hyväksy|hylkää|přijmout|přijímám|souhlasím|odmítnout|aceitar|aceito|concordo|rejeitar|recusar|acepto'
    + '|kabul|reddet|elfogad|elutasít|refuz|принять|принимаю|соглас|отклон|прийняти|погоджу|відхил|同意|許可|拒否|受け入れ|接受|拒绝|拒絕|동의|수락|거부|허용', 'i');
  const weak = /\b(understand|got it|necessary|essential)\b|^\W*(ok|okay|close|dismiss|continue)\W*$/i;  // on a button, not on a link
  const all = [...document.body.querySelectorAll('*')].slice(0, 60000);
  const shown = e => e.checkVisibility({visibilityProperty: true, opacityProperty: true});
  const seen = b => { const r = b.getBoundingClientRect(); return shown(b) && r.width > 1 && r.height > 1; };
  const over = e => getComputedStyle(e).position === 'fixed'
    || e.matches('dialog[open], [role=dialog], [role=alertdialog], [aria-modal=true]');
  const edge = e => getComputedStyle(e).position === 'sticky';
  const press = 'button, [role=button], input[type=submit], input[type=button]';
  const own = 'main, article, nav, h1';
  const notice = e => {
    if (!e.checkVisibility() || e.matches(own) || e.querySelector('main, article, nav')) return false;
    const text = e.innerText || '';
    if (!text.trim() || text.length > 4000 || !says(text) || !(plain.test(text) || other.test(text))) return false;
    return [...e.querySelectorAll(`a, ${press}`)].filter(seen)
      .some(b => { const t = (b.innerText || b.value || b.getAttribute('aria-label') || '').trim(); return t.length < 60 && (strong.test(t) || weak.test(t)) && (b.tagName !== 'A' || b.getAttribute('role') === 'button' || (over(e) && strong.test(t))); });
  };
  // the page beside a box: how much text there is outside its head and foot, and whether there is a picture
  const written = e => {
    let much = 0;
    const walk = document.createTreeWalker(e, NodeFilter.SHOW_TEXT);
    for (let n; (n = walk.nextNode());) {
      const p = n.parentElement;
      if (n.nodeValue.trim() && !p.closest('header, footer, nav, script, style, template, noscript') && shown(p)) much += n.nodeValue.trim().length;
    }
    return much;
  };
  let everything = null;
  const beside = e => (everything ??= written(document.body)) - written(e);
  const picture = e => [...document.querySelectorAll('img, video, svg, canvas')]
    .some(p => { const r = p.getBoundingClientRect(); return !e.contains(p) && !p.closest('header, footer, nav') && r.width > 120 && r.height > 80; });
  const heads = [...document.querySelectorAll('h1')].filter(shown);
  const main = heads.length ? heads : [...document.querySelectorAll('h2, h3')].filter(shown).slice(0, 1);
  const kept = new Map();
  const page = e => {
    if (kept.has(e)) return kept.get(e);
    const heading = main.find(h => e.contains(h)), rest = beside(e), size = (e.innerText || '').trim().length;
    // a heading in a box over the page is the notice's own, unless it is what a page about cookies is called
    const mine = heading && !main.some(h => !e.contains(h)) && (!over(e) || (heading.tagName === 'H1'
      && /policy|statement|how we use|richtlinie|erklärung|politique|política|informativa|beleid|erklæring|polityka|ポリシー|政策/i.test(heading.innerText || '')));
    const is = !!mine || (size > 600 && size > rest) || (!rest && !picture(e));
    kept.set(e, is);
    return is;
  };
  const found = all.filter(e => notice(e) && (over(e) || edge(e) || called(e)) && !page(e));
  // of boxes in boxes the innermost one, with those around it whose other words are about the notice, too: a box around it
  // may be the page itself, whatever its name is
  const drawn = e => [...e.querySelectorAll('img, video, svg, canvas')].some(p => { const r = p.getBoundingClientRect(); return r.width > 120 && r.height > 80; });
  const around = (p, e) => {
    if (drawn(p) || [...p.querySelectorAll('h1, h2, h3')].some(h => !e.contains(h) && (h.innerText || '').trim() && !/cookie|consent|privacy|datenschutz|gdpr/i.test(h.innerText))) return false;
    let near = 0, far = 0;
    const walk = document.createTreeWalker(p, NodeFilter.SHOW_TEXT);
    for (let n; (n = walk.nextNode());) {
      if (e.contains(n) || !n.parentElement.checkVisibility()) continue;
      const text = n.nodeValue.trim();
      if (about.test(text)) near += text.length; else far += text.length;
    }
    return far <= near / 2;
  };
  const go = [...new Set(found.filter(e => !found.some(o => o !== e && e.contains(o))).map(e => {
    let whole = e;
    for (let p = e.parentElement; p && p !== document.body && !p.matches('main, article, nav') && !page(p) && around(p, e); p = p.parentElement) whole = p;
    return whole;
  }))];
  for (const e of go) e.style.setProperty('display', 'none', 'important');
  if (go.length) {
    for (const e of all) {
      if (!e.checkVisibility() || getComputedStyle(e).position !== 'fixed' || (e.innerText || '').trim() || e.querySelector('img, video, svg, canvas')) continue;
      const r = e.getBoundingClientRect();
      if (r.width >= innerWidth * 0.95 && r.height >= innerHeight * 0.95) e.style.setProperty('display', 'none', 'important');
    }
    for (const e of [document.documentElement, document.body]) e.style.setProperty('overflow', 'visible', 'important');
  }
  // what is left and may be one, in any language: a box over the page, at an edge or named like it that speaks of using
  // cookies, or of cookies or privacy with something to press; a box in the page that would be one but for its place; a frame
  const more = 'עוגיות|ملفات تعريف|كوكيز|คุกกี้|kolačić|slapuk|sīkdat|küpsis|piškot|бисквит|колачић';
  const word = new RegExp(`${cookie}|${agreed}|${more}|privacy|datenschutz|privacidad|privacidade|confidentialité|personvern|prywatno|integritet|プライバシー|隐私|隱私|개인정보|конфиденц|information on (your|a) device`, 'i');
  const roots = all.filter(e => e.shadowRoot && shown(e));
  const words = e => (e.innerText || '') + (e.shadowRoot ? ' ' + [...e.shadowRoot.childNodes].filter(c => !['STYLE', 'SCRIPT'].includes(c.nodeName)).map(c => c.textContent).join(' ') : '');
  const tap = `${press}, a, label, [onclick], [class*=btn], [class*=button]`;
  const left = all.some(e => {
    if (!shown(e) || e.matches('body, main')) return false;
    const box = e.getBoundingClientRect(), placed = over(e) || edge(e) || named(e);
    if (e.tagName === 'IFRAME') return names.test([e.id, e.className, e.title, e.name, e.src].join(' ')) && box.height > 40;
    // a closed part of the page that nobody can read: said when it is called so, or is a component over the page
    if (!e.shadowRoot && !e.childNodes.length && box.width > 100 && box.height > 30 && (named(e) || (over(e) && e.tagName.includes('-')))) return true;
    const inside = roots.filter(r => e.contains(r));
    if (!placed && !inside.length && !e.querySelector(press)) return false;
    if (e.querySelector('main') || (!over(e) && !edge(e) && e.closest('footer'))) return false;
    const text = [words(e), ...inside.filter(r => r !== e).map(words)].join(' ').trim();
    if (!word.test(text)) return false;
    if (notice(e)) return true;
    if (!placed && !inside.includes(e)) return false;
    const pressed = [...e.querySelectorAll(tap)].some(seen) || inside.some(r => r.shadowRoot.querySelector(tap));
    return (plain.test(text) || other.test(text)) ? pressed || text.length > 40 : pressed && text.length > 40;
  });
  return {gone: go.length, left};
}
"""

# The lines of text of a page that can be seen, as the browser broke them, each with its box in CSS pixels.
_LINES_JS = r"""
({most, height}) => {
  const out = [], walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const block = e => { while (e && e !== document.body && getComputedStyle(e).display.startsWith('inline')) e = e.parentElement; return e; };
  // the box inside a line (a button, a tile) a text stands in: two of them are two words
  const atom = e => { while (e && e !== document.body && getComputedStyle(e).display === 'inline') e = e.parentElement; return e; };
  const clips = new Map();
  // the boxes around an element that cut off what does not fit in them
  const cut = e => {
    if (!e || e === document.body || e === document.documentElement) return [];
    if (!clips.has(e)) {
      const s = getComputedStyle(e), more = cut(e.parentElement);
      clips.set(e, s.overflowX !== 'visible' || s.overflowY !== 'visible' ? [e.getBoundingClientRect(), ...more] : more);
    }
    return clips.get(e);
  };
  const seen = (r, e) => { const x = r.x + r.width / 2, y = r.y + r.height / 2; return cut(e).every(c => x >= c.left && x <= c.right && y >= c.top && y <= c.bottom); };
  let node, last = null, inside = null, n = 0, gap = false;
  const put = (text, r, own) => {
    if (r.width < 1 || r.height < 4) return;
    const x = r.x + scrollX, y = r.y + scrollY;
    if (y < 0 || y + r.height > height || x < 0 || x + r.width > innerWidth + 1) return;
    const apart = last ? Math.max(x - last.x - last.w, last.x - x - r.width) : 0;
    if (last && last.own === own && Math.abs(y + r.height / 2 - last.y - last.h / 2) < Math.max(r.height, last.h) / 2 && apart >= -2 && apart < 4 * r.height) {
      const x1 = Math.max(last.x + last.w, x + r.width), y1 = Math.max(last.y + last.h, y + r.height);
      last.x = Math.min(last.x, x); last.y = Math.min(last.y, y);
      last.text += (gap ? ' ' : '') + text; last.w = x1 - last.x; last.h = y1 - last.y;
    } else out.push(last = {own, text, x, y, w: r.width, h: r.height});
    gap = false;
  };
  const range = document.createRange();
  const box = (a, b) => { range.setStart(node, a); range.setEnd(node, b); return [...range.getClientRects()].filter(r => r.width > 0); };
  while ((node = walk.nextNode()) && out.length < most && n < 40000) {
    const parent = node.parentElement, value = node.nodeValue;
    if (!parent || ['SCRIPT', 'STYLE', 'TEMPLATE'].includes(parent.tagName)) continue;
    if (!value.trim()) { gap = true; continue; }
    if (!parent.checkVisibility({opacityProperty: true, visibilityProperty: true})) continue;
    const box_ = atom(parent);
    if (box_ !== inside) { gap = true; inside = box_; }
    const own = block(parent), rx = /\S+/g;
    let m, end = 0;
    while ((m = rx.exec(value)) && out.length < most && n++ < 40000) {
      gap ||= m.index > end; end = m.index + m[0].length;
      const rects = box(m.index, end);
      if (!rects.length) continue;
      if (rects.length === 1) { if (seen(rects[0], parent)) put(m[0], rects[0], own); continue; }
      // a word over several lines (scripts without spaces): one piece per line
      let text = '', from = m.index, at = m.index, row = null;
      const done = to => { const r = box(from, to)[0]; if (text && r && seen(r, parent)) put(text, r, own); };
      for (const c of m[0]) {
        const r = box(at, at + c.length)[0];
        if (r && row !== null && Math.abs(r.y - row) > r.height / 2) { done(at); text = ''; from = at; row = r.y; }
        if (r && row === null) row = r.y;
        text += c; at += c.length; n++;
      }
      done(at);
    }
    gap ||= end < value.length;
  }
  return out.map(({text, x, y, w, h}) => ({text: text.length > 400 ? [...text].slice(0, 400).join('') : text, x, y, w, h}));
}
"""


# Whether the page has a form to sign in: with a password, or one that asks for the name first. "only": it is called so and
# asks for a name or a password as such, so it is nothing else, however much small print stands below.
_SIGN_IN_JS = r"""
() => {
  const word = '(sign|log)[ -]?(in|on)|anmelden|anmeldung|einloggen|inloggen|aanmelden|inici(ar|a|e) sesi[oó]n|acceder|identif[ií]cate|(se )?connecter|connexion|connectez-vous'
    + '|identifiez-vous|accedi|accesso|iniciar sess[aã]o|entrar|fazer login|logga in|logg inn|log ind|zaloguj|logowanie|kirjaudu|přihlá(sit|šení)|bejelentkezés|autentificare'
    + '|giriş yap|oturum aç|войти|вход|увійти|ログイン|サインイン|登录|登錄|登入|로그인';
  const says = new RegExp(`(?<![\\p{L}\\p{N}])(${word})(?![\\p{Script=Latin}\\p{Script=Cyrillic}\\p{N}])`, 'iu');
  const title = document.title, head = document.querySelector('h1, h2')?.innerText || '';
  const there = [...document.querySelectorAll('input')].filter(e => e.checkVisibility());
  const secret = there.some(e => e.type === 'password');
  const finds = e => e.type === 'search' || [e.name, e.id].some(n => /search|query|^q$/i.test(n)) || !!e.closest('[role=search]');
  const asks = there.some(e => e.form && ['email', 'text', 'tel'].includes(e.type) && !finds(e));
  if (!says.test(title + ' ' + head)) return secret ? 'also' : '';
  // called that and little more: "Sign in", "Sign in to Bay Notes", not "How to sign in without a password"
  const called = new RegExp(`^\\W*(${word})(?![\\p{Script=Latin}\\p{Script=Cyrillic}\\p{N}])(\\s+(to|with|bei|op|en|à|a|på|til|do)\\s.*|\\s*[|·:–-].*|\\W*)$`, 'iu');
  const name = there.some(e => e.form && (/username|email/.test(e.autocomplete || '') || /user|login|identifier/i.test(e.name + ' ' + e.id)));
  const only = (called.test(head.trim()) || called.test(title.trim())) && head.length < 80 && (secret || !document.querySelector('article'));
  return only && (secret || name) ? 'only' : secret || asks ? 'also' : '';
}
"""


PAGE_DENSITY = 2  # of the screen a page is laid out for, whenever it is drawn


def _page(request: dict) -> dict:
    """The picture of a page for the storyboard (``rushes.pages``): all of it with its lines, or only ``clip``, sharper."""
    from .cards import safe_card_data  # noqa: PLC0415

    timeout_ms, width, height = (int(request[k]) for k in ("timeout_ms", "width", "height"))
    ends = time.monotonic() + timeout_ms / 1000
    manager = _playwright_manager()
    pw = browser = context = None
    try:
        pw = manager.start()
        browser = pw.chromium.launch(**_chromium_launch_options(timeout_ms, 9))
        context = browser.new_context(
            viewport={"width": width, "height": height}, device_scale_factor=PAGE_DENSITY,
            color_scheme="light" if request["look"] == "light" else "dark", reduced_motion="reduce", locale="en-US",
            java_script_enabled=False, storage_state=None, service_workers="block",
        )  # fmt: skip
        context.clear_cookies()
        context.clear_permissions()
        page = context.new_page()
        page.set_default_timeout(timeout_ms)
        _guarded_goto(page, str(request["url"]), timeout_ms, page_only=True)
        try:  # its pictures; a slow one is left out rather than losing the page
            page.wait_for_load_state("load", timeout=max(1, min(12_000, (ends - time.monotonic() - 8) * 1000)))
        except Exception:  # noqa: BLE001
            pass
        notices = page.evaluate(_NOTICE_JS)
        whole = page.evaluate("() => Math.ceil(Math.max(document.documentElement.scrollHeight, document.body.scrollHeight))")
        full = max(height, min(int(whole), int(request["most"])))
        clip = request.get("clip") or {"x": 0, "y": 0, "width": width, "height": full}
        page.evaluate("() => document.getAnimations().forEach(a => { try { a.finish(); } catch { a.cancel(); } })")
        # drawn larger by the camera, not by a denser screen: that would ask for other pictures than the ones that were kept,
        # and move the lines
        # a page written from right to left that is wider than its window goes on to the left: the camera counts from there
        back = page.evaluate("() => { scrollTo(-1e6, 0); const x = -scrollX; scrollTo(0, 0); return x; }")
        clip = {**clip, "x": clip["x"] + back}
        ask = {"format": "png", "captureBeyondViewport": True, "clip": {**clip, "scale": float(request["scale"])}}
        shot = context.new_cdp_session(page).send("Page.captureScreenshot", ask)
        Path(request["image"]).write_bytes(base64.b64decode(shot["data"]))
        if line := request.get("line"):
            from .pages import plain  # noqa: PLC0415

            now = page.evaluate(_LINES_JS, {"most": 2000, "height": full})
            if not any(plain(x["text"]) == line["text"] and abs(x["x"] - line["box"][0]) < 3
                       and abs(x["y"] - line["box"][1]) < 3 for x in now):  # fmt: skip
                raise RuntimeError("the page is drawn another way than before")
        out = {"notices": notices["gone"], "notice_left": notices["left"], "height": full, "cut_off": int(whole) > full}
        if not request.get("clip"):
            out["lines"] = page.evaluate(_LINES_JS, {"most": 2000, "height": full})
            out["title"] = safe_card_data(page.title())[:300]
            out["sign_in"] = page.evaluate(_SIGN_IN_JS)
        return out
    finally:
        _close_quietly(context)
        _close_quietly(browser)
        _stop_quietly(pw, manager)


def _chromium_launch_options(timeout_ms: int, proxy_port: int) -> dict:
    from .cards import (  # noqa: PLC0415
        _DISABLED_BROWSER_FEATURES,
        _PLAYWRIGHT_DEFAULTS_MINOR,
        _PLAYWRIGHT_DISABLED_BROWSER_FEATURES,
        UNSUPPORTED_PLAYWRIGHT_ERROR,
    )
    from .closed import browser_args  # noqa: PLC0415

    installed = importlib.metadata.version("playwright")
    minor = tuple(int(part) for part in installed.split(".")[:2] if part.isdigit())
    inside_namespace = sys.platform.startswith("linux") and os.environ.get("_RUSHES_CARDS_NETWORK_NAMESPACE") == "1"
    if minor != _PLAYWRIGHT_DEFAULTS_MINOR and not inside_namespace:
        raise RuntimeError(UNSUPPORTED_PLAYWRIGHT_ERROR)

    return {
        "headless": True,
        "timeout": timeout_ms,
        "ignore_default_args": [f"--disable-features={','.join(_PLAYWRIGHT_DISABLED_BROWSER_FEATURES)}"],
        "args": [
            *browser_args(proxy_port),
            f"--disable-features={','.join(_DISABLED_BROWSER_FEATURES)}",
        ],
    }


def _capture_local(request: dict) -> dict:
    from .cards import (  # noqa: PLC0415
        _BOXES_JS,
        _local_route,
        _sanitize_local_html,
        safe_card_data,
    )

    source = Path(request["html"])
    image = Path(request["image"])
    phrase = str(request["phrase"])
    timeout_ms = int(request["timeout_ms"])
    manager = _playwright_manager()
    pw = browser = context = None
    proxy_guard = None
    try:
        proxy_guard = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        proxy_guard.bind(("127.0.0.1", 0))
        proxy_port = proxy_guard.getsockname()[1]
    except OSError:
        _close_quietly(proxy_guard)
        proxy_guard = None
        if not os.environ.get("_RUSHES_CARDS_NETWORK_NAMESPACE"):
            raise
        proxy_port = 9  # A fresh network namespace has no listeners.
    try:
        pw = manager.start()
        browser = pw.chromium.launch(**_chromium_launch_options(timeout_ms, proxy_port))
        context = browser.new_context(
            viewport={"width": 1920, "height": 1080},
            device_scale_factor=2,
            color_scheme="dark",
            locale="en-US",
            java_script_enabled=False,
            storage_state=None,
            service_workers="block",
        )
        context.clear_cookies()
        clear_permissions = getattr(context, "clear_permissions", None)
        if callable(clear_permissions):
            clear_permissions()
        page = context.new_page()
        page.set_default_timeout(timeout_ms)
        page.route("**/*", _local_route(source, html_body=_sanitize_local_html(source)))
        page.route_web_socket("**/*", lambda websocket: websocket.close())
        wedge_file = os.environ.get("_RUSHES_TEST_CARDS_WEDGE_PAGE")
        if wedge_file:
            Path(wedge_file).write_text(str(os.getpid()), encoding="utf-8")
            while True:
                time.sleep(60)
        page.goto(source.as_uri(), wait_until="domcontentloaded", timeout=timeout_ms)
        page.screenshot(path=str(image), full_page=True, animations="disabled", timeout=timeout_ms)
        boxes = page.evaluate(_BOXES_JS, {"phrase": phrase, "scale": 2})
        metadata = page.evaluate(
            """() => {
              const content = sels => { for (const s of sels) { const e = document.querySelector(s); if (e && e.content) return e.content; } return ''; };
              return {
                title: content(['meta[property="og:title"]', 'meta[name="title"]']) || document.title || '',
                publisher: content(['meta[property="og:site_name"]', 'meta[name="publisher"]', 'meta[name="application-name"]']),
                date: content(['meta[property="article:published_time"]', 'meta[name="date"]', 'meta[name="publication_date"]'])
              };
            }"""
        )
        return {
            "boxes": boxes,
            "metadata": safe_card_data(metadata),
            "network_warning": os.environ.get("_RUSHES_CARDS_NETWORK_WARNING")
            or (None if sys.platform.startswith("linux") else NETWORK_NAMESPACE_WARNING),
        }
    finally:
        _close_quietly(context)
        _close_quietly(browser)
        _stop_quietly(pw, manager)
        _close_quietly(proxy_guard)


def main() -> int:
    from .cards import safe_error  # noqa: PLC0415

    request_path, result_path = map(Path, sys.argv[1:3])
    try:
        request = json.loads(request_path.read_text(encoding="utf-8"))
        detached_file = os.environ.get("_RUSHES_TEST_CARDS_DETACHED_CHILD")
        if detached_file:
            child = subprocess.Popen(  # noqa: S603 - fixed interpreter used only by the containment regression hook
                [sys.executable, "-c", "import time; time.sleep(60)"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            Path(detached_file).write_text(str(child.pid), encoding="utf-8")
            value = {}
        else:
            if request["operation"] == "info":
                value = _browser_info()
            elif request["operation"] == "capture_local":
                value = _capture_local(request)
            elif request["operation"] == "page":
                value = _page(request)
            else:
                value = _capture(request)
        result = {"ok": True, "value": value}
    except Exception as error:  # noqa: BLE001 - errors cross the process boundary as inert fixed-vocabulary data
        result = {
            "ok": False,
            "error_kind": "value" if isinstance(error, (TypeError, ValueError)) else "runtime",
            "error": safe_error(error),
            "playwright_error": isinstance(error, (ImportError, ModuleNotFoundError))
            or type(error).__module__.startswith("playwright."),
        }
    _write_result(result_path, result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
