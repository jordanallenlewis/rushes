"""Labelled drawn web pages with and without consent notices, third set."""

PAGES: list[dict] = [
    {
        "name": "permits-question-strip",
        "lang": "en",
        "html": """<style>body{margin:0;font:19px/1.5 Arial;color:#0b0c0c}.ask{background:#f3f2f1;padding:20px 40px 30px}.ask h2{margin:0 0 10px;font-size:24px}.ask button{background:#00703c;color:#fff;border:0;padding:9px 14px;margin-right:14px;font-size:18px}.black{background:#0b0c0c;color:#fff;padding:12px 40px}.body{padding:24px 40px;max-width:720px}.start{display:inline-block;background:#00703c;color:#fff;padding:12px 18px}</style>
<div class="ask" role="region" aria-label="Cookies on Tidewater Permits"><h2>Cookies on this service</h2><p>We use some essential cookies to make this service work.</p><p>We'd like to set analytics cookies as well, so we can understand how people use it and make improvements.</p><form><button name="c" value="y">Accept analytics cookies</button><button name="c" value="n">Reject analytics cookies</button><a href="#v">View cookies</a></form></div>
<div class="black"><b>Tidewater Permits</b></div>
<div class="body"><p>Mooring and slipways</p><h1>Apply for a visitor mooring</h1><p>Use this service to reserve a mooring for up to 14 nights. You need the length and draught of your boat.</p><p>It takes around ten minutes. You cannot save your answers and come back.</p><a class="start" href="#s">Start now</a><h2>Other ways to apply</h2><p>Paper forms are held at the harbour office.</p></div>""",
        "gone": ["Cookies on this service", "set analytics cookies as well", "Reject analytics cookies", "View cookies"],
        "keep": ["Mooring and slipways", "Apply for a visitor mooring", "Start now", "Paper forms are held"],
        "unsure": False,
    },
    {
        "name": "ski-hire-tabbed-dialog",
        "lang": "en",
        "html": """<style>body{margin:0;font:16px/1.5 Verdana,sans-serif;background:#eef4f9}.nav{background:#103a5c;color:#fff;padding:16px 26px}.nav span{margin-left:22px}.hero{padding:26px}.price{display:inline-block;background:#fff;padding:16px;margin:8px 8px 0 0;width:190px}dialog{position:fixed;top:12%;width:560px;border:0;border-radius:12px;box-shadow:0 0 0 2000px rgba(0,0,0,.5);padding:0;font-size:14px}.tabs{display:flex;border-bottom:1px solid #ccc}.tabs span{flex:1;text-align:center;padding:14px}.tabs .on{border-bottom:3px solid #1767b5;color:#1767b5}.pane{padding:18px 24px}.acts{display:flex;gap:8px;padding:0 24px 22px}.acts button{flex:1;padding:12px}</style>
<div class="nav"><b>Larch &amp; Ledge Ski Hire</b><span>Skis</span><span>Boots</span><span>Resorts</span></div>
<div class="hero"><h1>Pick up tonight, ski first thing</h1><p>Our huts open at seven and close when the last skier is back. Sharpening is included in every booking.</p><div class="price"><b>Beginner set</b><br>19 per day</div><div class="price"><b>Touring set</b><br>34 per day</div><div class="price"><b>Child helmet</b><br>free with boots</div><p>Lost a pole? Tell us and we lend you another.</p></div>
<dialog open aria-modal="true"><div class="tabs"><span class="on">Consent</span><span>Details</span><span>About</span></div><div class="pane"><h3>This website uses cookies</h3><p>We use cookies to personalise content and ads, to provide social media features and to analyse our traffic. We also share information about your use of our site with our social media, advertising and analytics partners who may combine it with other information that you've provided to them.</p><p><label><input type="checkbox" checked disabled> Necessary</label> <label><input type="checkbox"> Statistics</label> <label><input type="checkbox"> Marketing</label></p></div><div class="acts"><button>Deny</button><button>Allow selection</button><button>Allow all</button></div></dialog>""",
        "gone": ["This website uses cookies", "personalise content and ads", "Allow selection", "Statistics"],
        "keep": ["Ledge Ski Hire", "Pick up tonight", "Touring set", "Lost a pole?"],
        "unsure": False,
    },
    {
        "name": "radio-schedule-toast",
        "lang": "en",
        "html": """<style>body{margin:0;font:17px/1.5 'Trebuchet MS',sans-serif;background:#111;color:#eee}main{padding:30px 60px 60px}table{border-collapse:collapse;width:100%}td{border-top:1px solid #444;padding:12px 6px}aside{position:absolute;top:22px;right:22px;width:290px;background:#fffbe8;color:#222;padding:16px 18px;border-left:6px solid #e0a800;font-size:14px}aside svg{float:left;margin-right:10px}</style>
<main><p>Gravel FM 98.2</p><h1>Tonight on air</h1><table><tr><td>18:00</td><td>The Slow Drive Home</td></tr><tr><td>20:00</td><td>Accordions of the World</td></tr><tr><td>22:00</td><td>Quiet Hours with Odette Marl</td></tr></table><p>Requests are read out after the ten o'clock news. Please keep them shorter than the song.</p></main>
<aside aria-live="polite"><svg width="30" height="30" aria-hidden="true"><circle cx="15" cy="15" r="13" fill="#c98f3d"/><circle cx="10" cy="11" r="2"/><circle cx="19" cy="18" r="2"/></svg><b>Heads up: cookies</b><p>We store a handful of cookies to keep the player running and to see which shows people return to. No adverts, ever.</p><button>Okay, got it</button> <a href="#more">Tell me more</a></aside>""",
        "gone": ["Heads up: cookies", "We store a handful of cookies", "Okay, got it", "Tell me more"],
        "keep": ["Gravel FM 98.2", "Tonight on air", "Accordions of the World", "Requests are read out"],
        "unsure": False,
    },
    {
        "name": "tile-catalogue-storing-on-device",
        "lang": "en",
        "html": """<style>body{margin:0;font:15px/1.5 Helvetica,Arial,sans-serif}.top{display:flex;justify-content:space-between;padding:20px 34px;border-bottom:1px solid #eee}.cols{display:flex;gap:30px;padding:24px 34px}.filters{width:180px}.list{flex:1;display:grid;grid-template-columns:1fr 1fr;gap:16px}.list div{background:#f4efe8;padding:26px 16px}#ot-sdk{position:fixed;bottom:0;left:0;width:100%;box-sizing:border-box;background:#fff;box-shadow:0 0 18px rgba(0,0,0,.3);padding:22px 34px}#ot-sdk .row{display:flex;gap:40px;align-items:center}#ot-sdk .btns{display:flex;flex-direction:column;gap:8px;min-width:220px}#ot-sdk button{padding:11px;border:1px solid #234;background:#234;color:#fff}#ot-sdk .x{position:absolute;top:6px;right:10px;background:none;color:#000;border:0}</style>
<div class="top"><b>Marrow Street Tiles</b><span>Kitchen / Bath / Outdoor / Samples</span></div>
<div class="cols"><div class="filters"><b>Filter by</b><p><label><input type="checkbox"> Matt glaze</label></p><p><label><input type="checkbox"> Frost proof</label></p></div><div class="list"><div>Chalk hexagon, 6 cm</div><div>Bottle green metro</div><div>Speckled skirting</div><div>Terracotta half moon</div></div></div>
<div id="ot-sdk"><div role="dialog" aria-label="Privacy"><button class="x" aria-label="Close">×</button><div class="row"><div>By clicking “Accept All Cookies”, you agree to the storing of cookies on your device to enhance site navigation, analyze site usage, and assist in our marketing efforts. <a href="#cn">Cookie Notice</a></div><div class="btns"><button>Cookies Settings</button><button>Reject All</button><button>Accept All Cookies</button></div></div></div></div>""",
        "gone": ["you agree to the storing of cookies", "Cookie Notice", "Cookies Settings", "Reject All"],
        "keep": ["Marrow Street Tiles", "Frost proof", "Speckled skirting", "Terracotta half moon"],
        "unsure": False,
    },
    {
        "name": "dentist-opt-out-sale",
        "lang": "en",
        "html": """<style>body{margin:0;font:17px/1.6 Calibri,Arial}.band{background:#dff3f0;padding:40px 8%}.info{padding:20px 8%}.privacy-choice{position:fixed;left:50%;top:50%;transform:translate(-50%,-50%);width:440px;background:#fff;border:1px solid #888;padding:24px;text-align:center;font-size:15px}.privacy-choice p{margin:8px 0 16px}</style>
<section class="band"><p>Elm Fork Dental</p><h1>Gentle care for nervous patients</h1><p>Tell us before your visit and we will book you a longer appointment, a blanket and a hygienist who does not chat.</p></section>
<section class="info"><h2>New patients</h2><p>Bring your insurance card and a list of any medicines you take.</p><p>Same-day emergencies: call before 9 a.m.</p></section>
<div class="privacy-choice"><strong>Your privacy choices</strong><p>This site uses cookies and similar technologies, some provided by third parties, that may be considered a “sale” or “sharing” of personal information under state law. You can opt out at any time.</p><button>Do not sell or share my information</button><p><button>Accept and close</button></p></div>""",
        "gone": ["Your privacy choices", "This site uses cookies and similar", "Do not sell or share", "Accept and close"],
        "keep": ["Elm Fork Dental", "Gentle care for nervous", "New patients", "Same-day emergencies"],
        "unsure": False,
    },
    {
        "name": "ferry-header-phone-line",
        "lang": "en",
        "html": """<style>body{margin:0;font:16px/1.5 Tahoma,sans-serif}header{position:sticky;top:0;background:#fff;box-shadow:0 1px 5px #999}.tel{padding:6px 24px;background:#123;color:#fff;font-size:13px}.ck{padding:10px 24px;background:#ffe9a8;font-size:14px;display:flex;gap:12px}.ck p{margin:0;flex:1}.menu{padding:14px 24px;display:flex;gap:24px}.txt{padding:20px 24px;max-width:760px}</style>
<header><div class="tel">Booking line open 8 to 6: 0555 010 144</div><div class="ck"><p>Skerry Ferries uses cookies for bookings, statistics and advertising. Is that all right with you?</p><button>Yes, that's fine</button><button>No, only what's needed</button><a href="#c">How we use them</a></div><div class="menu"><b>Skerry Ferries</b><a href="#1">Timetable</a><a href="#2">Vehicles</a><a href="#3">Live sailings</a></div></header>
<div class="txt"><h1>Sailings to the outer isles</h1><p>The morning boat calls at both piers. In a strong westerly it may skip the smaller one, and we will text you if so.</p><p>Bicycles travel free, and so do well-behaved goats.</p></div>""",
        "gone": ["uses cookies for bookings", "Yes, that's fine", "only what's needed", "How we use them"],
        "keep": ["Booking line open 8 to 6", "Timetable", "Live sailings", "Sailings to the outer isles"],
        "unsure": False,
    },
    {
        "name": "podcast-player-dock",
        "lang": "en",
        "html": """<style>body{margin:0;font:16px/1.55 system-ui;background:#faf7ff}.ep{max-width:680px;margin:auto;padding:24px 20px 220px}.dock{position:fixed;inset:auto 0 0 0;background:#2b1d44;color:#fff}.player{display:flex;gap:18px;align-items:center;padding:14px 24px}.player i{flex:1;height:4px;background:#8a74b8}.consent{padding:14px 24px;background:#fff;color:#222;font-size:14px;border-top:1px solid #ccc}.consent a{margin-left:16px;text-decoration:underline}</style>
<div class="ep"><p>Dust &amp; Vinyl, a podcast</p><h1>Episode 61: The organ in the barn</h1><p>A farmer buys a church organ for the price of a tractor tyre, then has to learn how to play it.</p><h3>In this episode</h3><p>Pipes made of wood, mice in the bellows, and one unforgettable harvest supper.</p></div>
<div class="dock"><div class="consent" data-nosnippet>May we use cookies to measure how our episodes are listened to? You can change your mind later. <a href="#y">Allow</a><a href="#n">Don't allow</a><a href="#i">Privacy details</a></div><div class="player"><button>Play</button><span>The organ in the barn (preview)</span><i></i><span>42:17</span></div></div>""",
        "gone": ["May we use cookies to measure", "Don't allow", "Privacy details"],
        "keep": ["The organ in the barn (preview)", "42:17", "Episode 61", "mice in the bellows"],
        "unsure": False,
    },
    {
        "name": "allotment-seed-swap-footer",
        "lang": "en",
        "html": """<style>body{margin:0;font:16px/1.6 Georgia,serif}.p{padding:20px 10%}footer{background:#304a2f;color:#e9f2e4;padding:24px 10%;font-size:14px}footer ul{list-style:none;padding:0;display:flex;gap:20px}footer form{border:1px dashed #9b9;padding:12px;margin:14px 0}</style>
<div class="p"><h2>Bramblewick Seed Swap</h2><h1>Swap day is the second Sunday</h1><p>Bring seeds in paper envelopes with the name and the year. If you have nothing to swap, bring a cake.</p><p>We cannot take potatoes this year because of blight.</p></div>
<footer><ul><li>Find the hall</li><li>Seed list</li><li>Volunteers</li></ul><form><label>We'd like to use optional cookies to learn which pages are useful. Necessary cookies are always on.</label><br><input type="submit" value="Accept optional cookies"> <input type="submit" value="Turn them down"> <a href="#k" style="color:#fff">Full cookie list</a></form><p>Bramblewick Seed Swap is run by neighbours since 1998.</p></footer>""",
        "gone": ["use optional cookies to learn", "Full cookie list"],
        "keep": ["Find the hall", "Volunteers", "is run by neighbours since", "bring a cake", "because of blight"],
        "unsure": False,
    },
    {
        "name": "moebelhaus-ebenen",
        "lang": "de",
        "html": """<style>body{margin:0;font:16px/1.5 'Segoe UI',sans-serif}.kopf{padding:18px 30px;display:flex;gap:26px;background:#f7f3ee}.raum{padding:20px 30px}.raum ul{columns:2}.schleier{position:fixed;inset:0;background:rgba(20,20,20,.6);display:grid;place-items:center}.fenster{background:#fff;width:640px;padding:26px 30px;font-size:14px;max-height:90vh;overflow:auto}.zeile{display:flex;justify-content:space-between;border-top:1px solid #ddd;padding:9px 0}.knopf{display:grid;grid-template-columns:1fr 1fr;gap:10px;margin-top:14px}.knopf button{padding:12px}</style>
<div class="kopf"><b>Tischlerei Holunderhof</b><span>Tische</span><span>Regale</span><span>Werkstatt</span></div>
<div class="raum"><h1>Ein Tisch für zwölf Personen</h1><p>Unsere Esche kommt aus einem Umkreis von vierzig Kilometern und trocknet drei Jahre in der Scheune.</p><ul><li>Länge nach Wunsch</li><li>Geölt oder geseift</li><li>Lieferung mit Aufbau</li><li>Zehn Jahre Garantie</li></ul></div>
<div class="schleier"><div class="fenster" role="dialog"><h2>Wir benötigen Ihre Zustimmung</h2><p>Wir verwenden Cookies und ähnliche Technologien auf unserer Website und verarbeiten personenbezogene Daten von Ihnen (z. B. die IP-Adresse), um Inhalte zu personalisieren, Medien von Drittanbietern einzubinden oder Zugriffe zu analysieren. Sie sind unter 16 Jahre alt? Dann bitten Sie Ihre Erziehungsberechtigten um Erlaubnis.</p><div class="zeile"><span>Essenziell (3 Dienste)</span><span>immer aktiv</span></div><div class="zeile"><span>Statistik (1 Dienst)</span><input type="checkbox"></div><div class="zeile"><span>Marketing (4 Dienste)</span><input type="checkbox"></div><div class="knopf"><button>Weiter ohne Einwilligung</button><button>Alles annehmen</button></div><p><a href="#d">Datenschutz</a> • <a href="#i">Impressum</a></p></div></div>""",
        "gone": ["Wir benötigen Ihre Zustimmung", "Medien von Drittanbietern", "Weiter ohne Einwilligung", "Impressum"],
        "keep": ["Tischlerei Holunderhof", "Ein Tisch für zwölf Personen", "Geölt oder geseift", "Zehn Jahre Garantie"],
        "unsure": False,
    },
    {
        "name": "theatre-traceurs-panneau",
        "lang": "fr",
        "html": """<style>body{margin:0;font:17px/1.55 'Gill Sans',Arial}.titre{padding:26px 40px;background:#7b1e3a;color:#fff}.dates{padding:20px 40px}.dates dt{font-weight:bold;margin-top:12px}#tac-root{position:fixed;bottom:20px;left:50%;margin-left:-330px;width:660px;box-sizing:border-box;background:#222;color:#fff;padding:18px 22px;font:14px/1.5 Arial;border-radius:6px}#tac-root button{padding:9px 14px;margin:6px 6px 0 0}</style>
<div id="tac-root"><div id="tac-alert"><strong>Ce site utilise des cookies et vous donne le contrôle</strong> sur ce que vous souhaitez activer. Certains services tiers, comme la vidéo ou la billetterie, déposent leurs propres traceurs.<br><button>✓ OK, tout accepter</button><button>✗ Interdire tous les cookies</button><button>Personnaliser</button> <a style="color:#fff" href="#pc">Politique de confidentialité</a></div></div>
<div class="titre"><b>Théâtre de la Verrière</b><h1>Une saison à hauteur d'enfant</h1></div>
<dl class="dates"><dt>Le renard et la marmite</dt><dd>Marionnettes, dès 4 ans, samedi 14 h 30</dd><dt>Bruits de couloir</dt><dd>Théâtre d'objets, dès 7 ans, dimanche 16 h</dd><dt>La nuit des ombres</dt><dd>Séance unique, entrée libre dans la limite des places</dd></dl>""",
        "gone": [
            "vous donne le contrôle",
            "déposent leurs propres traceurs",
            "Interdire tous les cookies",
            "Politique de confidentialité",
        ],
        "keep": ["Théâtre de la Verrière", "Une saison à hauteur", "Bruits de couloir", "entrée libre dans la limite"],
        "unsure": False,
    },
    {
        "name": "erabliere-temoins",
        "lang": "fr",
        "html": """<style>body{margin:0;font:16px/1.6 Arial}.c{max-width:820px;margin:auto;padding:24px}.boite{background:#eaf2ff;border:1px solid #88a;padding:14px 18px;margin:0 0 20px;position:relative}.boite .f{position:absolute;right:8px;top:6px;border:0;background:none;font-size:20px}</style>
<div class="c"><section class="boite" aria-label="Témoins"><button class="f" title="Fermer">×</button><p>Nous utilisons des témoins de navigation afin d'assurer le bon fonctionnement du site et d'en mesurer la fréquentation.</p><p><button>J'accepte</button> <button>Je refuse</button> <a href="#t">Gérer mes témoins</a></p></section>
<h2>Érablière du Ruisseau Gelé</h2><h1>La cabane ouvre le 1er mars</h1><p>Le repas est servi à volonté, par tablées de huit. La tire sur la neige est offerte à tous ceux qui montent à pied.</p><p>Réservez par téléphone, de préférence le matin.</p><p>Balades en traîneau si la neige le permet</p></div>""",
        "gone": ["Nous utilisons des témoins", "Je refuse", "Gérer mes témoins"],
        "keep": ["Érablière du Ruisseau Gelé", "La cabane ouvre", "La tire sur la neige", "Balades en traîneau"],
        "unsure": False,
    },
    {
        "name": "camping-pinar-tabla-cookies",
        "lang": "es",
        "html": """<style>body{margin:0;font:16px/1.5 Arial}.foto{height:120px;background:linear-gradient(#7ec0ee,#d9c48f)}.t{padding:16px 28px;max-width:800px}.panel{position:fixed;top:0;right:0;bottom:0;width:360px;background:#fff;border-left:1px solid #999;padding:22px;box-sizing:border-box;overflow:auto;font-size:14px}.panel table{width:100%;border-collapse:collapse}.panel td{border-bottom:1px solid #ddd;padding:8px 2px}.panel button{display:block;width:100%;padding:11px;margin-top:8px}</style>
<div class="foto"></div><div class="t"><p>Camping El Pinar Alto</p><h1>Duerme entre pinos</h1><p>Parcelas de setenta metros con sombra natural. El silencio empieza a las once.</p><p>Bungalow para cuatro, desde 58 €</p><p>El río queda a cinco minutos andando.</p></div>
<div class="panel" tabindex="-1"><h3>Configura las cookies</h3><p>Este sitio emplea cookies técnicas y, solo si lo autorizas, cookies de análisis y de publicidad comportamental basadas en tus hábitos de navegación.</p><table><tr><td>Técnicas</td><td>Siempre activas</td></tr><tr><td>De análisis</td><td><input type="checkbox"></td></tr><tr><td>De publicidad</td><td><input type="checkbox"></td></tr></table><button>Aceptar todas</button><button>Rechazar todas</button><button>Guardar configuración</button></div>""",
        "gone": ["Configura las cookies", "Este sitio emplea cookies", "Siempre activas", "Guardar configuración"],
        "keep": ["Camping El Pinar Alto", "Duerme entre pinos", "Bungalow para cuatro", "cinco minutos andando"],
        "unsure": False,
    },
    {
        "name": "liuteria-velo-informativa",
        "lang": "it",
        "html": """<style>body{margin:0;font:18px/1.6 Garamond,serif;background:#fbf6ea}.p{padding:30px 60px;max-width:700px}.inf{position:fixed;left:0;right:0;bottom:0;background:#fff;border-top:4px solid #6b3e1d;padding:20px 60px;font:14px/1.5 Arial}.inf ul{display:flex;gap:12px;list-style:none;padding:0;margin:12px 0 0}.inf li a{display:block;border:1px solid #6b3e1d;padding:9px 16px}</style>
<div class="p"><p>Liuteria Passo Corto</p><h1>Come nasce un violino</h1><p>La tavola si ricava da un abete cresciuto lentamente, all'ombra. Prima di toccarla con la sgorbia la lasciamo riposare otto inverni.</p><p>La vernice richiede venti mani e molta pazienza.</p><p>Visite in bottega su appuntamento</p></div>
<div class="inf"><b>Informativa</b><div>Questo sito e gli strumenti terzi da questo utilizzati si avvalgono di cookie necessari al funzionamento ed utili alle finalità illustrate nella cookie policy. Usa il pulsante “Rifiuta” per continuare senza prestare il consenso.</div><ul><li><a href="#1">Rifiuta</a></li><li><a href="#2">Accetta</a></li><li><a href="#3">Scegli e personalizza</a></li></ul></div>""",
        "gone": ["Informativa", "strumenti terzi da questo utilizzati", "Scegli e personalizza"],
        "keep": ["Liuteria Passo Corto", "Come nasce un violino", "venti mani e molta pazienza", "Visite in bottega"],
        "unsure": False,
    },
    {
        "name": "cooperativa-cafe-lgpd",
        "lang": "pt",
        "html": """<style>body{margin:0;font:16px/1.55 Roboto,Arial}.n{background:#4b2e1e;color:#fff;padding:16px 24px}.g{display:grid;grid-template-columns:2fr 1fr;gap:24px;padding:24px}.lado{background:#f5ece2;padding:16px}.lgpd{position:fixed;bottom:16px;left:16px;right:16px;background:#fff;border-radius:8px;box-shadow:0 4px 24px rgba(0,0,0,.35);display:flex;align-items:center;gap:20px;padding:16px 20px;font-size:14px}.lgpd .b{background:#4b2e1e;color:#fff;padding:10px 20px;white-space:nowrap;cursor:pointer}</style>
<div class="n">Cooperativa Café da Serra Fria</div>
<div class="g"><div><h1>Colheita termina com grãos mais doces</h1><p>As noites frias de julho atrasaram a secagem, mas os provadores dizem que valeu a pena esperar.</p><p>São quarenta e duas famílias, cada uma com o seu terreiro.</p></div><div class="lado"><b>Cotação do dia</b><p>Saca de 60 kg: em alta</p><p>Próxima assembleia: dia 12</p></div></div>
<div class="lgpd"><span>Nós usamos cookies e outras tecnologias semelhantes para melhorar a sua experiência, de acordo com a nossa <a href="#p">Política de Privacidade</a> e, ao continuar navegando, você concorda com estas condições.</span><div class="b" role="button">Entendi e fechar</div></div>""",
        "gone": ["Nós usamos cookies", "Política de Privacidade", "você concorda com estas", "Entendi e fechar"],
        "keep": ["Cooperativa Café da Serra Fria", "Colheita termina", "Cotação do dia", "Próxima assembleia"],
        "unsure": False,
    },
    {
        "name": "zwembad-kopbalk",
        "lang": "nl",
        "html": """<style>body{margin:0;font:16px/1.5 Arial}.header{background:#0077a8;color:#fff}.header .naam{padding:16px 28px;font-size:24px}.header .cookie{background:#005a80;padding:10px 28px;font-size:14px}.header .cookie a{color:#fff;margin-left:12px}.header .tabs{padding:10px 28px;display:flex;gap:22px}.inh{padding:20px 28px}</style>
<div class="header"><div class="naam">Zwembad De Waterlelie</div><div class="tabs"><span>Tarieven</span><span>Zwemles</span><span>Banenzwemmen</span></div><div class="cookie">Wij plaatsen functionele en analytische cookies. Voor video's hebben we uw toestemming nodig.<a href="#j">Toestaan</a><a href="#n">Liever niet</a><a href="#m">Meer over cookies</a></div></div>
<div class="inh"><h1>Buitenbad gaat weer open</h1><p>Vanaf 1 mei is het buitenbad elke dag open. Het water is dan nog fris, dus neem een warme trui mee voor na afloop.</p><p>De kluisjes werken met een munt van 50 cent.</p><p>Kaartverkoop aan de balie</p></div>""",
        "gone": ["Wij plaatsen functionele", "Toestaan", "Liever niet", "Meer over cookies"],
        "keep": ["Zwembad De Waterlelie", "Banenzwemmen", "Zwemles", "Buitenbad gaat weer open"],
        "unsure": False,
    },
    {
        "name": "bokhandel-kakor-blad",
        "lang": "sv",
        "html": """<style>body{margin:0;font:17px/1.55 Georgia,serif}.s{padding:24px 32px}.hylla{display:flex;gap:14px}.hylla p{background:#efe6d6;padding:18px;width:170px;margin:0}cookie-sheet{display:block;position:fixed;left:0;right:0;bottom:0;background:#fff;border-radius:18px 18px 0 0;box-shadow:0 -6px 30px rgba(0,0,0,.4);padding:22px 32px;font:15px/1.5 Arial}cookie-sheet button{border-radius:20px;padding:10px 22px;margin-right:8px}</style>
<div class="s"><p>Bokhandeln Blå Dörren</p><h1>Vinterns högläsning</h1><p>Vi har valt tre böcker som tål att läsas långsamt, gärna med te och en filt inom räckhåll.</p><div class="hylla"><p>Fyrvaktarens dotter, 189 kr</p><p>Tretton sorters snö, 215 kr</p><p>Tystnaden i Ålvik, 165 kr</p></div><p>Vi slår in presenter utan kostnad.</p></div>
<cookie-sheet><h3>Får vi bjuda på en kaka?</h3><p>Den här webbplatsen använder kakor för att komma ihåg din varukorg och för att föra statistik över besök. Du bestämmer själv vilka som får sparas i din webbläsare.</p><button>Tillåt alla</button><button>Endast nödvändiga</button><button>Välj själv</button></cookie-sheet>""",
        "gone": ["Får vi bjuda på en kaka?", "Den här webbplatsen använder kakor", "Endast nödvändiga", "Välj själv"],
        "keep": ["Bokhandeln Blå Dörren", "Vinterns högläsning", "Tretton sorters snö", "Vi slår in presenter"],
        "unsure": False,
    },
    {
        "name": "portal-ogrodnik-rodo-sciana",
        "lang": "pl",
        "html": """<style>body{margin:0;font:16px/1.5 Arial}.logo{font-size:30px;padding:14px 24px;color:#2c6e2f}.art{padding:0 24px;max-width:720px}.rodo{position:fixed;top:0;left:0;width:100%;height:100%;background:#fff;z-index:9999;overflow:auto;font-size:13px}.rodo>div{max-width:760px;margin:30px auto;padding:0 20px}.rodo .stopka{display:flex;justify-content:flex-end;gap:12px}.rodo button{padding:14px 22px}</style>
<div class="logo">Ogrodnik Codzienny</div><div class="art"><h1>Kiedy przycinać jabłonie</h1><p>Najlepszy jest koniec lutego, gdy mróz już odpuszcza, a pąki jeszcze śpią. Tnij nad oczkiem skierowanym na zewnątrz.</p><p>Rany większe niż moneta posmaruj maścią.</p><p>Czytaj też: bielenie pni</p></div>
<div class="rodo"><div><h2>Szanowna Użytkowniczko, Szanowny Użytkowniku</h2><p>Klikając „Przejdź do serwisu”, zgadzasz się na przetwarzanie przez nas i naszych 97 Zaufanych Partnerów Twoich danych osobowych zapisywanych w plikach cookies, w celu wyświetlania dopasowanych reklam, pomiaru ich skuteczności oraz badania odbiorców.</p><p>Zgoda jest dobrowolna. Możesz ją cofnąć w dowolnym momencie albo odmówić jej wyrażenia, wybierając „Ustawienia zaawansowane”.</p><p>Administratorem danych jest wydawca serwisu. Masz prawo dostępu do danych, ich sprostowania, usunięcia i ograniczenia przetwarzania.</p><div class="stopka"><button>USTAWIENIA</button><button>PRZEJDŹ DALEJ</button></div></div></div>""",
        "gone": ["Szanowna Użytkowniczko", "97 Zaufanych Partnerów", "Administratorem danych jest", "PRZEJDŹ DALEJ"],
        "keep": ["Ogrodnik Codzienny", "Kiedy przycinać jabłonie", "Rany większe niż moneta", "bielenie pni"],
        "unsure": False,
    },
    {
        "name": "cabana-munte-bara",
        "lang": "ro",
        "html": """<style>body{margin:0;font:16px/1.6 Arial}.jos{background:#3d2b1f;color:#fff;display:grid;grid-template-columns:1fr 1fr 2fr;gap:24px;padding:20px 26px;font-size:14px}.gdpr{background:#fce4d6;color:#222;padding:12px}.c{padding:16px 26px;max-width:760px}</style>
<div class="c"><b>Cabana Piatra Ursului</b> &nbsp; Camere &nbsp; Trasee &nbsp; Contact<h1>Drumul spre cabană este deschis</h1><p>Zăpada a fost curățată până la poarta de jos. De acolo mai urcați douăzeci de minute pe jos, iar bagajele le aducem noi cu sania.</p><p>Seara servim ciorbă și plăcinte cu brânză.</p><p>Loc în cameră comună: 70 lei</p></div>
<div class="jos"><div>Telefon la cabană: 0555 010 188</div><div>Vremea sus: minus șase grade</div><div class="gdpr"><span>Folosim module cookie pentru a analiza traficul și a vă reține preferințele. </span><a href="#a">Accept toate</a> | <a href="#r">Refuz</a> | <a href="#p">Politica de utilizare cookie</a></div></div>""",
        "gone": ["Folosim module cookie", "Accept toate", "Politica de utilizare"],
        "keep": ["Telefon la cabană", "Vremea sus", "Drumul spre cabană", "ciorbă și plăcinte", "Loc în cameră comună"],
        "unsure": False,
    },
    {
        "name": "onsen-bus-kuukkii-mado",
        "lang": "ja",
        "html": """<style>body{margin:0;font:16px/1.8 'Noto Sans CJK JP',sans-serif}.top{background:#1b5e4a;color:#fff;padding:14px 30px}.jikoku{padding:16px 30px}.jikoku td{border:1px solid #bbb;padding:8px 18px}.madoguchi{position:fixed;right:24px;top:90px;width:340px;background:#fff;border:2px solid #1b5e4a;padding:18px;font-size:14px}.madoguchi .bt{display:flex;gap:8px}.madoguchi .bt button{flex:1;padding:10px 0}</style>
<div class="top">山あいバス　時刻表・運賃</div>
<div class="jikoku"><h1>湯けむり線の時刻表</h1><table><tr><td>駅前</td><td>8:10</td><td>10:40</td></tr><tr><td>滝見橋</td><td>8:32</td><td>11:02</td></tr></table><p>積雪のときは、滝見橋で折り返し運転となります。</p><p>運賃は降車時にお支払いください。</p></div>
<div class="madoguchi" role="dialog"><b>Cookieの利用について</b><p>利便性の向上とアクセス解析のため、Cookieを使用しています。使用を許可する項目をお選びください。</p><div class="bt"><button>必須のみ</button><button>すべて許可する</button></div><p><a href="#s">Cookieの設定を変更</a></p></div>""",
        "gone": ["Cookieの利用について", "利便性の向上と", "必須のみ", "Cookieの設定を変更"],
        "keep": ["山あいバス", "湯けむり線の時刻表", "滝見橋で折り返し", "運賃は降車時に"],
        "unsure": False,
    },
    {
        "name": "hodinarstvi-stin-okno",
        "lang": "cs",
        "html": """<style>body{margin:0;font:16px/1.55 Cambria,serif}.z{padding:18px 36px;border-bottom:2px solid #333}.o{padding:14px 36px;max-width:720px}</style>
<div><template shadowrootmode="open"><style>.box{position:fixed;left:20px;bottom:20px;width:380px;background:#f9f9f9;border:1px solid #666;border-radius:10px;padding:18px;font:14px/1.5 Arial}.box a{display:inline-block;background:#333;color:#fff;padding:8px 14px;margin:6px 6px 0 0}</style><div class="box"><strong>Vážíme si vašeho soukromí</strong><p>Používáme cookies, abychom vám usnadnili prohlížení webu a mohli analyzovat výkon a používání stránek.</p><a href="#1">Přijmout vše</a><a href="#2">Odmítnout vše</a><a href="#3">Upravit nastavení</a></div></template></div>
<div class="z"><b>Hodinářství U Zvonu</b> &nbsp; Opravy &nbsp; Prodej &nbsp; O nás</div><div class="o"><h1>Kukačky zase kukají</h1><p>Starý mistr nám přenechal bednu měchů a pérek, a tak můžeme znovu opravovat i kukačkové hodiny.</p><p>Oprava trvá asi tři týdny a kukačku před vydáním dva dny posloucháme.</p><p>V sobotu máme zavřeno</p></div>""",
        "gone": ["Vážíme si vašeho soukromí", "Používáme cookies, abychom", "Odmítnout vše", "Upravit nastavení"],
        "keep": ["Hodinářství U Zvonu", "Kukačky zase kukají", "Oprava trvá asi tři týdny", "V sobotu máme zavřeno"],
        "unsure": False,
    },
    {
        "name": "maktabat-alwaha-nafidha",
        "lang": "ar",
        "html": """<style>body{margin:0}.kl{font:17px/1.8 Tahoma,Arial}.aala{background:#5b3a1a;color:#fff;padding:16px 30px}.matn{padding:12px 30px;max-width:760px}.khus{position:fixed;inset:0;background:rgba(0,0,0,.45)}.khus form{position:absolute;bottom:40px;left:40px;width:420px;background:#fff;color:#111;padding:22px;font-size:15px}</style>
<div class="kl" dir="rtl"><div class="aala">مكتبة الواحة &nbsp; | &nbsp; الفهرس &nbsp; | &nbsp; الإعارة</div><div class="matn"><h1>أمسية قراءة تحت النخيل</h1><p>نلتقي مساء الخميس في حديقة المكتبة لقراءة قصص قصيرة كتبها طلاب المدينة.</p><p>الدخول مجاني، ويُرجى إحضار كرسي صغير.</p><p>تستمر الإعارة ثلاثة أسابيع</p></div>
<div class="khus"><form><b>خصوصيتك تهمنا</b><p>يستخدم هذا الموقع ملفات تعريف الارتباط لتحسين تجربتك وتحليل عدد الزيارات. يمكنك قبولها جميعاً أو الاكتفاء بالضرورية منها.</p><button>قبول الجميع</button> <button>الضرورية فقط</button> <a href="#s">سياسة الخصوصية</a></form></div></div>""",
        "gone": ["خصوصيتك تهمنا", "يستخدم هذا الموقع ملفات", "الضرورية فقط", "سياسة الخصوصية"],
        "keep": ["مكتبة الواحة", "أمسية قراءة تحت النخيل", "إحضار كرسي صغير", "تستمر الإعارة"],
        "unsure": False,
    },
    {
        "name": "cykelforening-samtykke-fold",
        "lang": "da",
        "html": """<style>body{margin:0;font:16px/1.6 Arial}.w{max-width:760px;margin:auto;padding:20px 20px 200px}.vindue{position:fixed;bottom:0;right:0;width:420px;background:#14213d;color:#fff;padding:20px 24px;box-sizing:border-box;font-size:14px}.vindue summary{cursor:pointer}.vindue button{background:#fca311;border:0;padding:10px 16px;margin-top:10px}</style>
<div class="w"><h3>Cykelforeningen Medvind</h3><h1>Årets lange tur går mod vest</h1><p>Vi kører 140 kilometer på to dage og sover på en højskole undervejs. Følgebilen har pumpe, plaster og rugbrød med.</p><p>Tempoet passer til den langsomste, og det skal ingen være ked af at være.</p><p>Tilmelding senest den 10. juni</p></div>
<div class="vindue"><p>Medvind og vores samarbejdspartnere bruger cookies til statistik og målrettet markedsføring. Du kan altid trække dit samtykke tilbage.</p><details open><summary>Hvad siger jeg ja til?</summary><p>Funktionelle, statistiske og marketingcookies fra i alt 9 udbydere.</p></details><button>Accepter alle</button> <button>Afvis alle</button></div>""",
        "gone": ["vores samarbejdspartnere bruger cookies", "Hvad siger jeg ja til?", "fra i alt 9 udbydere", "Afvis alle"],
        "keep": ["Cykelforeningen Medvind", "Årets lange tur", "Tempoet passer til", "Tilmelding senest"],
        "unsure": False,
    },
    {
        "name": "sign-in-blocked-by-browser",
        "lang": "en",
        "html": """<style>body{margin:0;font:17px/1.6 Arial;background:#f1f3f5}.modal{width:520px;margin:70px auto;background:#fff;border:1px solid #ccc;border-radius:8px;padding:30px}.modal button{padding:10px 20px}</style>
<div class="modal cookie-warning" role="alertdialog"><p>Wren Payroll</p><h1>We can't sign you in</h1><p>Your browser is blocking cookies. We need them to keep you signed in, so please allow cookies for this site and try again.</p><ol><li>Open your browser's settings</li><li>Look for Privacy, then Cookies</li><li>Choose “Allow” and reload this page</li></ol><button>Try again</button> <a href="#h">Get help from your payroll office</a><p>Error reference: CK-403</p></div>""",
        "gone": [],
        "keep": ["We can't sign you in", "Your browser is blocking cookies", "Look for Privacy", "Try again", "Error reference"],
        "unsure": False,
    },
    {
        "name": "reader-shell-fixed-everything",
        "lang": "en",
        "html": """<style>html,body{margin:0;height:100%;overflow:hidden}.cookie-consent-root{position:fixed;inset:0;z-index:99999;display:grid;grid-template:56px 1fr 50px/240px 1fr;font:16px/1.6 system-ui;background:#fff}.a{grid-column:1/3;background:#233;color:#fff;padding:14px 20px}.b{border-right:1px solid #ddd;padding:14px 20px}.c{overflow:auto;padding:14px 30px}.d{grid-column:1/3;border-top:1px solid #ddd;padding:12px 20px}</style>
<div class="cookie-consent-root" role="dialog"><div class="a">Inkwell Reader</div><div class="b"><p>Chapter 1</p><p>Chapter 2</p><p>Appendix: privacy</p></div><div class="c"><h1>Chapter 2: The lock-keeper's agreement</h1><p>He would accept the letters, he said, but only if she agreed to read them aloud. She consented, and put the biscuits on the table.</p><p>Outside, the barges were waiting for the water to rise. Nobody on them knew that the gate had not been opened since the war.</p></div><div class="d">Page 31 of 208 <button>Previous</button> <button>Continue</button></div></div>""",
        "gone": [],
        "keep": ["Inkwell Reader", "The lock-keeper's agreement", "He would accept the letters", "Page 31 of 208", "Continue"],
        "unsure": False,
    },
    {
        "name": "support-chat-about-tracking",
        "lang": "en",
        "html": """<style>body{margin:0;font:16px/1.5 Arial}.m{padding:24px 34px;max-width:620px}.chat{position:fixed;right:20px;bottom:20px;width:330px;border:1px solid #bbb;border-radius:12px;background:#fff;box-shadow:0 5px 25px rgba(0,0,0,.3);font-size:14px}.chat .t{background:#5a31a8;color:#fff;padding:12px 16px;border-radius:12px 12px 0 0}.chat .l{padding:12px 16px}.chat .l p{background:#f0ecfa;padding:8px 10px;border-radius:8px}.chat .q button{margin:3px}</style>
<div class="m"><b>Moss &amp; Kettle Camping Stoves</b><h1>Help with your order</h1><p>Orders placed before noon leave the same day. You can follow the parcel from the link on your receipt.</p><p>Spare gaskets are sent free of charge.</p></div>
<div class="chat" role="dialog" aria-label="Chat"><div class="t">Chat with Imre, usually replies in 5 min</div><div class="l"><p>Hello! You asked why the shop forgets your basket.</p><p>We use cookies to remember it, so if you clear them it goes empty. Did you reject cookies when you first visited?</p><div class="q"><button>Yes, I did</button><button>No</button><button>Not sure</button></div></div></div>""",
        "gone": [],
        "keep": [
            "Chat with Imre",
            "You asked why the shop forgets",
            "We use cookies to remember it",
            "Not sure",
            "Spare gaskets",
        ],
        "unsure": False,
    },
    {
        "name": "consent-log-admin-toolbar",
        "lang": "en",
        "html": """<style>body{margin:0;font:14px/1.5 'Segoe UI',Arial}.head{padding:12px 24px;background:#1d2733;color:#fff}.tools{position:sticky;top:0;background:#eef1f4;padding:10px 24px;border-bottom:1px solid #bbb}.tools button{margin-right:6px;padding:6px 12px}table{border-collapse:collapse;margin:18px 24px;width:90%}td,th{border:1px solid #ccc;padding:8px;text-align:left}</style>
<div class="head">Sentinel Row, site manager</div>
<div class="tools" id="cookie-toolbar"><b>3 cookies need review</b> <button>Accept selected</button><button>Reject selected</button><button>Set category</button><a href="#x">Export cookie report</a></div>
<table><tr><th>Name</th><th>Found on</th><th>Category</th></tr><tr><td><input type="checkbox"> basket_ref</td><td>/shop</td><td>Necessary</td></tr><tr><td><input type="checkbox"> visit_len</td><td>all pages</td><td>Statistics</td></tr><tr><td><input type="checkbox"> promo_seen</td><td>/offers</td><td>Marketing</td></tr></table>
<p style="padding:0 24px">Last scan finished at 04:12. Next scan on Thursday.</p>""",
        "gone": [],
        "keep": ["3 cookies need review", "Reject selected", "Export cookie report", "visit_len", "Last scan finished"],
        "unsure": False,
    },
    {
        "name": "biscuit-box-builder-dialog",
        "lang": "en",
        "html": """<style>body{margin:0;font:16px/1.5 'Trebuchet MS'}.s{padding:22px 32px}.veil{position:fixed;inset:0;background:rgba(60,30,10,.5)}.cookie-modal{position:absolute;top:80px;left:50%;margin-left:-240px;width:480px;box-sizing:border-box;background:#fff8ee;padding:24px;border-radius:14px}.cookie-modal label{display:block;padding:7px 0;border-bottom:1px solid #edc}.cookie-modal button{margin-top:14px;padding:10px 18px}</style>
<div class="s"><b>Tumble &amp; Rye</b><h1>Cookies by post</h1><p>A dozen in a tin, baked on the morning we send them.</p><p>Tins come back to us for a refill at half price.</p></div>
<div class="veil"><div class="cookie-modal" role="dialog" aria-modal="true"><h2>Choose your cookies</h2><p>We use real butter in all cookies. Select the kinds you would like and we will share them evenly across the tin.</p><label><input type="checkbox" checked> Ginger snap</label><label><input type="checkbox"> Oat and raisin</label><label><input type="checkbox"> Third-party cookies: guest baker's choice</label><button>Accept all twelve</button> <button>Save my selection</button></div></div>""",
        "gone": [],
        "keep": [
            "Choose your cookies",
            "We use real butter in all cookies",
            "Oat and raisin",
            "Save my selection",
            "Cookies by post",
        ],
        "unsure": False,
    },
    {
        "name": "compliance-course-quiz",
        "lang": "en",
        "html": """<style>body{margin:0;font:17px/1.55 Arial}.w{max-width:760px;margin:auto;padding:22px}.opt{border:2px solid #cdd;border-radius:8px;padding:12px 16px;margin:12px 0;background:#fafcfc}.opt small{display:block;color:#666}.next{position:fixed;bottom:0;left:0;right:0;background:#fff;border-top:1px solid #aaa;padding:12px 24px;text-align:right}</style>
<div class="w"><p>Plain Data Academy, module 4</p><h1>Question 7: which wording is fair?</h1><p>Three shops ask visitors for permission. Pick the one that leaves people a free choice.</p><div class="opt cookie-banner"><input type="radio" name="q"> By using this website you accept our cookies. [OK]<small>Shop A</small></div><div class="opt cookie-banner"><input type="radio" name="q"> We would like to set optional cookies. [Accept] [Decline]<small>Shop B</small></div><div class="opt cookie-banner"><input type="radio" name="q"> We value your privacy. [Accept all] [Learn more]<small>Shop C</small></div><p>Hint: count the buttons.</p></div>
<div class="next">7 of 12 answered <button>Submit my choice</button></div>""",
        "gone": [],
        "keep": [
            "By using this website you accept",
            "We would like to set optional cookies",
            "We value your privacy",
            "Hint: count the buttons",
            "7 of 12 answered",
        ],
        "unsure": False,
    },
    {
        "name": "forum-thread-quoted-popup",
        "lang": "en",
        "html": """<style>body{margin:0;font:15px/1.5 Verdana}.bar{background:#456;color:#fff;padding:10px 20px}.post{border:1px solid #bcd;margin:14px 20px;display:flex}.who{width:130px;background:#eef4f8;padding:12px}.say{padding:12px;flex:1}blockquote{border-left:4px solid #999;margin:8px 0;padding:6px 12px;background:#f7f7f7}</style>
<div class="bar">Tinkerers' Bench forum / Browsers / Annoyances</div>
<div class="post"><div class="who">solder_sue</div><div class="say"><h2>This box comes back on every page</h2><p>My local newspaper shows me this again and again:</p><blockquote><p>We and our 340 partners store and access information on your device.</p><p>[Agree] [Manage settings]</p></blockquote><p>I click the second one, switch everything off, and it returns the next day.</p></div></div>
<div class="post"><div class="who">old_ohm</div><div class="say"><p>That is because your refusal is itself stored in a cookie, and you delete cookies when you close the browser.</p><p>Make an exception for that one site.</p></div></div>
<div class="post"><div class="who">solder_sue</div><div class="say">Solved, thank you both.</div></div>""",
        "gone": [],
        "keep": [
            "We and our 340 partners",
            "[Agree] [Manage settings]",
            "This box comes back",
            "your refusal is itself stored",
            "Solved, thank you both",
        ],
        "unsure": False,
    },
    {
        "name": "film-club-legal-footer",
        "lang": "en",
        "html": """<style>body{margin:0;font:16px/1.6 Georgia}.p{padding:24px 9%}.legal{background:#1a1a1a;color:#bbb;padding:24px 9%;font:13px/1.7 Arial}.legal a{color:#ddd;margin-right:18px}</style>
<div class="p"><b>Back Row Film Club</b><h1>Thursday: a thriller about a lighthouse</h1><p>Doors at seven, film at half past. The projector is older than most of us, so expect one short pause for a reel change.</p><p>Members may bring a guest for free.</p></div>
<div class="legal gdpr-footer"><p><a href="#1">Accessibility</a><a href="#2">Terms of use</a><a href="#3">Privacy policy</a><a href="#4">Cookie settings</a><a href="#5">Complaints</a></p><p>Back Row Film Club is a registered society. Films are shown under a non-commercial licence; recording is not permitted.</p><p>Ticket data is kept for one season and then deleted.</p></div>""",
        "gone": [],
        "keep": [
            "Cookie settings",
            "Privacy policy",
            "Films are shown under",
            "Ticket data is kept",
            "Members may bring a guest",
        ],
        "unsure": False,
    },
    {
        "name": "stadtwerke-datenschutz-widerruf",
        "lang": "de",
        "html": """<style>body{margin:0;font:16px/1.6 Arial}.o{background:#e8f0e0;padding:14px 30px}.x{padding:16px 30px;max-width:780px}.kasten{background:#f3f3f3;border:1px solid #bbb;padding:16px;margin:18px 0}</style>
<div class="o"><b>Stadtwerke Auenbrück</b> – Strom – Wasser – Nahwärme</div>
<div class="x"><h1>Datenschutzerklärung</h1><h2>§ 5 Einsatz von Cookies</h2><p>Unsere Website verwendet Cookies. Das sind kleine Textdateien, die Ihr Browser auf Ihrem Endgerät ablegt. Rechtsgrundlage ist Ihre Einwilligung, soweit die Cookies nicht technisch notwendig sind.</p><div class="kasten cookie-consent" id="consent-box"><p><b>Ihr aktueller Status:</b> nur notwendige Cookies zugelassen</p><button>Einwilligung ändern</button> <button>Einwilligung widerrufen</button></div><h2>§ 6 Zählerdaten</h2><p>Den Stand Ihres Zählers speichern wir für die Dauer des Vertrags und danach zehn Jahre.</p><p>Beauftragte für den Datenschutz: Zimmer 14</p></div>""",
        "gone": [],
        "keep": [
            "Unsere Website verwendet Cookies",
            "nur notwendige Cookies zugelassen",
            "Einwilligung widerrufen",
            "§ 6 Zählerdaten",
            "Den Stand Ihres Zählers",
        ],
        "unsure": False,
    },
    {
        "name": "lexique-numerique-mediatheque",
        "lang": "fr",
        "html": """<style>body{margin:0;font:17px/1.6 Georgia,serif}.lettres{position:sticky;top:0;background:#fff;border-bottom:1px solid #aaa;padding:10px 30px;font-family:Arial}.lettres a{margin-right:14px}dl{padding:0 30px;max-width:740px}dt{font-weight:bold;margin-top:16px}</style>
<div style="padding:20px 30px 0"><p>Médiathèque des Quatre Vents</p><h1>Petit lexique du numérique</h1></div>
<div class="lettres">Aller à : <a href="#b">Bandeau</a><a href="#c">Cookie</a><a href="#d">Consentement</a><a href="#p">Pixel</a></div>
<dl><dt>Bandeau de consentement</dt><dd>Fenêtre qui s'affiche à la première visite, par exemple : « Nous utilisons des cookies pour améliorer votre expérience. Accepter ou refuser ? »</dd><dt>Témoin de connexion</dt><dd>Petit fichier déposé par un site sur votre ordinateur. En français, on dit aussi « mouchard » quand on est fâché.</dd><dt>Traceur</dt><dd>Tout procédé qui permet de suivre un visiteur d'une page à l'autre.</dd></dl><p style="padding:0 30px">Atelier gratuit tous les mardis, sur inscription.</p>""",
        "gone": [],
        "keep": [
            "Consentement",
            "Nous utilisons des cookies pour",
            "Petit fichier déposé",
            "Petit lexique du numérique",
            "Atelier gratuit",
        ],
        "unsure": False,
    },
    {
        "name": "clinica-consentimiento-firma",
        "lang": "es",
        "html": """<style>body{margin:0;font:16px/1.55 Arial;background:#f6fafb}.f{padding:18px 30px}.consent-overlay{position:fixed;inset:0;background:rgba(0,40,60,.5)}.consent-overlay>div{position:absolute;left:50%;top:40px;transform:translateX(-50%);width:600px;background:#fff;padding:26px;box-sizing:border-box}.consent-overlay button{padding:11px 20px;margin-right:8px}</style>
<div class="f"><b>Clínica Dental Los Tilos</b><h1>Su cita del martes</h1><p>Le esperamos a las 10:15 en la segunda planta. Venga con diez minutos de antelación.</p></div>
<div class="consent-overlay" id="consent-manager"><div role="dialog"><h2>Consentimiento informado</h2><p>Antes de la extracción necesitamos su autorización. Le hemos explicado los riesgos habituales y las alternativas al tratamiento.</p><p><label><input type="checkbox"> Acepto que se utilice anestesia local</label></p><p><label><input type="checkbox"> Autorizo el uso de mis radiografías con fines docentes</label></p><button>Aceptar y firmar</button><button>No acepto</button><p><a href="#pp">Política de privacidad de la clínica</a></p></div></div>""",
        "gone": [],
        "keep": ["Consentimiento informado", "Acepto que se utilice", "Aceptar y firmar", "No acepto", "Su cita del martes"],
        "unsure": False,
    },
    {
        "name": "koekfabriek-afhaalbalk",
        "lang": "nl",
        "html": """<style>body{margin:0;font:17px/1.5 Arial;background:#fdf3e3}.i{padding:22px 34px 150px;max-width:700px}#cookie-notice{position:fixed;left:0;right:0;bottom:0;background:#6d3b12;color:#fff;padding:16px 34px;display:flex;gap:16px;align-items:center}#cookie-notice span{flex:1}</style>
<div class="i"><p>Koekfabriek Het Suikerschip</p><h1>Proeverij op zaterdag</h1><p>Loop mee langs de ovens en leer waarom een stroopkoek nooit helemaal recht is. Kinderen mogen zelf deeg steken.</p><p>De rondleiding duurt een uur en eindigt in het winkeltje.</p></div>
<div id="cookie-notice"><span>Onze koekjes zijn vanaf vandaag ook af te halen. Bestel voor vier uur en kies zelf uw tijd.</span><button>Akkoord, bestellen</button><button>Later</button><a href="#v" style="color:#fff">Meer informatie</a></div>""",
        "gone": [],
        "keep": ["Onze koekjes zijn vanaf vandaag", "Akkoord, bestellen", "Meer informatie", "Proeverij op zaterdag"],
        "unsure": False,
    },
    {
        "name": "bank-wylaczone-ciasteczka",
        "lang": "pl",
        "html": """<style>body{margin:0;font:16px/1.55 Arial}.g{background:#004d40;color:#fff;padding:14px 28px}.blad{border:2px solid #c62828;background:#fff5f5;padding:18px 24px;margin:24px 28px;max-width:680px}.p{padding:0 28px;max-width:720px}</style>
<div class="g">Kasa Oszczędnościowa Wierzba</div>
<div class="blad cookies-info"><h2>Obsługa plików cookies jest wyłączona</h2><p>Ta strona wymaga plików cookies. Bez nich nie możemy bezpiecznie utrzymać połączenia z Twoim kontem.</p><button>Sprawdź ponownie</button></div>
<div class="p"><h3>Jak włączyć obsługę?</h3><p>Otwórz ustawienia przeglądarki, wybierz „Prywatność” i zezwól na pliki z naszej domeny.</p><p>Możesz też zadzwonić do oddziału i wykonać przelew przez telefon.</p><p>Kod błędu: W-17</p></div>""",
        "gone": [],
        "keep": [
            "Obsługa plików cookies jest",
            "Ta strona wymaga plików cookies",
            "Sprawdź ponownie",
            "Jak włączyć obsługę?",
            "Kod błędu",
        ],
        "unsure": False,
    },
    {
        "name": "kukkii-reshipi-koteibaa",
        "lang": "ja",
        "html": """<style>body{margin:0;font:16px/1.8 'Noto Sans CJK JP',sans-serif}.cookie-bar{position:sticky;top:0;background:#fff3d9;border-bottom:2px solid #e6b450;padding:10px 26px}.cookie-bar a{margin-right:16px}.r{padding:10px 26px 100px;max-width:700px}.shita{position:fixed;bottom:0;left:0;right:0;background:#fff;border-top:1px solid #ccc;padding:12px 26px}</style>
<div class="cookie-bar"><a href="#1">クッキーの種類</a><a href="#2">材料</a><a href="#3">焼き方</a><a href="#4">保存について</a></div>
<div class="r"><p>こむぎ台所</p><h1>さくさく型抜きクッキー</h1><p>このレシピでは、クッキーを二種類使用した詰め合わせを作ります。生地は一時間以上冷やしてください。</p><h3>材料</h3><p>薄力粉 200g、バター 100g、砂糖 70g、卵黄 1個</p><p>170度で十二分、ふちが色づくまで焼きます。</p></div>
<div class="shita">クッキーの設定温度：170度　<button>タイマーを開始</button> <button>閉じる</button></div>""",
        "gone": [],
        "keep": ["クッキーの種類", "クッキーを二種類使用した", "クッキーの設定温度", "タイマーを開始", "さくさく型抜き"],
        "unsure": False,
    },
    {
        "name": "belediye-kvkk-riza-formu",
        "lang": "tr",
        "html": """<style>body{margin:0;font:16px/1.55 Arial}.u{background:#8c1c13;color:#fff;padding:14px 28px}.f{padding:16px 28px;max-width:720px}.f input[type=text]{display:block;width:320px;padding:8px;margin:6px 0 14px}.riza{background:#f4f4f4;border-left:5px solid #8c1c13;padding:14px 18px}</style>
<div class="u">Çınarlı Belediyesi Kültür Merkezi</div>
<form class="f"><h1>Ebru kursu başvurusu</h1><p>Kurs sekiz hafta sürer, malzemeler bizden. Her grup en fazla on kişidir.</p><label>Adınız ve soyadınız<input type="text"></label><label>Doğum yılınız<input type="text"></label><div class="riza consent-banner"><b>Açık rıza metni</b><p>Kişisel verilerimin kurs kaydı amacıyla işlenmesini kabul ediyorum.</p><label><input type="radio" name="r"> Kabul ediyorum</label> <label><input type="radio" name="r"> Kabul etmiyorum</label><p><a href="#k">Aydınlatma metnini oku</a></p></div><p><button>Başvuruyu gönder</button></p></form>""",
        "gone": [],
        "keep": ["Açık rıza metni", "Kişisel verilerimin", "Kabul etmiyorum", "Aydınlatma metnini oku", "Başvuruyu gönder"],
        "unsure": False,
    },
    {
        "name": "brauzer-spravka-voprosy",
        "lang": "ru",
        "html": """<style>body{margin:0;font:16px/1.6 Arial}.k{display:flex}.l{position:fixed;top:0;bottom:0;left:0;width:230px;background:#f0f3f7;padding:20px;box-sizing:border-box}.p{margin-left:230px;padding:20px 34px;max-width:680px}.vopros{border-bottom:1px solid #ddd;padding:8px 0}</style>
<div class="k"><div class="l cookie-notice__menu"><b>Справка «Снегирь»</b><p>Начало работы</p><p>Файлы cookie</p><p>Закладки</p></div><div class="p"><h1>Файлы cookie</h1><div class="vopros"><h3>Почему сайты просят принять cookie?</h3><p>Закон требует, чтобы сайт спросил вас, прежде чем сохранять данные для рекламы. Можно нажать «Принять» или «Отклонить».</p></div><div class="vopros"><h3>Как удалить сохранённые файлы?</h3><p>Откройте настройки браузера, раздел «Приватность», и нажмите кнопку очистки.</p></div><p>Помогла ли вам эта статья?</p><button>Да</button> <button>Нет, не помогла</button></div></div>""",
        "gone": [],
        "keep": [
            "Справка «Снегирь»",
            "Почему сайты просят принять",
            "Можно нажать «Принять»",
            "Помогла ли вам",
            "Нет, не помогла",
        ],
        "unsure": False,
    },
    {
        "name": "wangzhan-weihu-gonggao",
        "lang": "zh",
        "html": """<style>body{margin:0;font:16px/1.8 'Noto Sans CJK SC',sans-serif}.gdpr-cookie-banner{position:fixed;bottom:0;left:0;right:0;background:#263238;color:#fff;padding:16px 32px}.gdpr-cookie-banner button{margin-left:14px;padding:6px 18px}.n{padding:20px 32px 120px;max-width:760px}</style>
<div class="n"><p>柳溪镇图书馆</p><h1>自习室座位预约</h1><p>座位每天早上七点开放预约，每人每天最多四小时。超过二十分钟未到，座位将自动释放。</p><p>请勿在自习室内用餐，热水间在二楼东侧。</p><p>寒假期间照常开放</p></div>
<div class="gdpr-cookie-banner">系统将于本周六凌晨两点至五点维护，期间无法使用预约服务，请提前安排。<button>我知道了</button><button>查看公告</button></div>""",
        "gone": [],
        "keep": ["系统将于本周六", "我知道了", "查看公告", "自习室座位预约", "寒假期间照常开放"],
        "unsure": False,
    },
    {
        "name": "saunaseura-saannot-ikkuna",
        "lang": "fi",
        "html": """<style>body{margin:0;font:17px/1.55 Georgia}.y{padding:20px 34px;max-width:720px}.ikk{position:fixed;right:30px;bottom:30px;width:380px;background:#fff;border:1px solid #654;box-shadow:0 0 0 3000px rgba(0,0,0,.35);padding:22px;font:15px/1.5 Arial}</style>
<div class="y"><b>Lammenrannan saunaseura</b><h1>Varaa saunavuoro</h1><p>Puut ovat vajassa ja vesi kannetaan järvestä. Viimeinen vuoro alkaa kello yhdeksän illalla.</p><p>Avannon pitävät auki vapaaehtoiset.</p></div>
<div class="ikk privacy-popup" role="dialog"><h3>Hyväksytkö säännöt?</h3><p>Käyttämällä saunaa hyväksyt seuran järjestyssäännöt. Kuvaaminen on kielletty kaikkien yksityisyyden vuoksi.</p><p><a href="#s">Lue säännöt</a></p><button>Hyväksyn</button> <button>En hyväksy</button></div>""",
        "gone": [],
        "keep": ["Hyväksytkö säännöt?", "Käyttämällä saunaa hyväksyt", "Lue säännöt", "En hyväksy", "Varaa saunavuoro"],
        "unsure": False,
    },
    {
        "name": "delivery-delay-and-cookies-bar",
        "lang": "en",
        "html": """<style>body{margin:0;font:16px/1.5 Arial}.msg{background:#fff1c2;border-bottom:1px solid #d9b84a;padding:12px 30px;font-size:15px}.m{padding:18px 30px;max-width:760px}</style>
<div class="msg">Parcels to the islands are running two days late because of the storm. We use cookies on this site and assume you are happy with that. Orders over £40 still ship free. <button>Close</button></div>
<div class="m"><b>Lantern Lane Candles</b><h1>Beeswax pillars</h1><p>Poured slowly in the back room, then left for a week before anyone is allowed to light one.</p><p>Tall pillar, burns for sixty hours</p><p>Wicks are plain cotton and need trimming.</p></div>""",
        "gone": ["We use cookies on this site"],
        "keep": ["Parcels to the islands", "still ship free", "Lantern Lane Candles", "Tall pillar"],
        "unsure": True,
    },
    {
        "name": "choir-small-print-one-line",
        "lang": "en",
        "html": """<style>body{margin:0;font:18px/1.6 Palatino,serif}.c{max-width:680px;margin:auto;padding:24px}.end{border-top:1px solid #bbb;font-size:13px;color:#666;padding-top:10px}</style>
<div class="c"><h2>The Weirside Singers</h2><h1>Come and sing on Tuesdays</h1><p>No audition and no solos unless you want one. We rehearse in the old school, and the tea is ready at the interval.</p><p>Our summer concert is on 21 June.</p><p class="end">© The Weirside Singers, registered charity. This website uses cookies, and by staying you agree to them. Photographs by our second altos.</p></div>""",
        "gone": ["This website uses cookies"],
        "keep": ["registered charity", "Photographs by our second altos", "Our summer concert", "Come and sing on Tuesdays"],
        "unsure": True,
    },
    {
        "name": "sportverein-hinweise-fenster",
        "lang": "de",
        "html": """<style>body{margin:0;font:16px/1.55 Arial}.v{padding:20px 32px;max-width:720px}.h{position:fixed;left:50%;bottom:30px;width:560px;margin-left:-280px;box-sizing:border-box;background:#fff;border:3px solid #1e4fa3;padding:20px}</style>
<div class="v"><b>Turnverein Eichenwinkel</b><h1>Neue Zeiten ab Oktober</h1><p>Das Kinderturnen beginnt künftig um 16 Uhr, die Rückenschule um 19 Uhr. Bitte Hallenschuhe mitbringen.</p><p>Probetraining jederzeit möglich</p></div>
<div class="h"><p>Willkommen beim Turnverein! Am Samstag bleibt die Halle wegen des Bodens geschlossen, und mit dem Besuch dieser Seite erklären Sie sich mit unseren Cookies einverstanden. Das Sommerfest findet trotzdem statt.</p><button>Alles klar</button></div>""",
        "gone": ["erklären Sie sich mit unseren Cookies"],
        "keep": [
            "Am Samstag bleibt die Halle",
            "Das Sommerfest findet trotzdem",
            "Neue Zeiten ab Oktober",
            "Probetraining jederzeit",
        ],
        "unsure": True,
    },
    {
        "name": "blog-huerto-parrafo",
        "lang": "es",
        "html": """<style>body{margin:0;font:18px/1.65 Georgia;background:#fcfdf8}.b{max-width:640px;margin:auto;padding:24px}</style>
<div class="b"><p>El huerto de la terraza</p><h1>Tomates en macetas pequeñas</h1><p>Con veinte litros de tierra basta para una planta. Lo importante es regar poco y a menudo, siempre por la mañana.</p><p>Por cierto, este blog guarda cookies para saber cuántos sois; si seguís leyendo, entiendo que os parece bien.</p><p>Cuando salgan las primeras flores, sacudid las ramas con cuidado para ayudar a las abejas.</p><p>La semana que viene: albahaca</p></div>""",
        "gone": ["este blog guarda cookies"],
        "keep": [
            "Con veinte litros de tierra",
            "Cuando salgan las primeras flores",
            "Tomates en macetas pequeñas",
            "La semana que viene",
        ],
        "unsure": True,
    },
    {
        "name": "termalfurdo-klubkartya-sav",
        "lang": "hu",
        "html": """<style>body{margin:0;font:16px/1.55 Arial}.t{padding:20px 32px 150px;max-width:720px}.also{position:fixed;bottom:0;left:0;right:0;background:#00695c;color:#fff;padding:16px 32px}</style>
<div class="t"><b>Nádas Termálfürdő</b><h1>Téli nyitvatartás</h1><p>A külső medence hóesésben is nyitva van, a víz 36 fokos. A szaunát óránként felöntjük levendulával.</p><p>Törölközőt a pénztárnál lehet kölcsönözni.</p><p>Parkolás a hátsó udvarban</p></div>
<div class="also">Klubkártyával 15% kedvezményt adunk minden belépőre, az oldal pedig sütiket használ, amelyeket a böngészéssel Ön elfogad. <a href="#k" style="color:#fff">Kérem a klubkártyát</a> <button>Rendben</button></div>""",
        "gone": ["az oldal pedig sütiket használ"],
        "keep": ["Klubkártyával 15% kedvezményt", "Kérem a klubkártyát", "Téli nyitvatartás", "Parkolás a hátsó udvarban"],
        "unsure": True,
    },
]
