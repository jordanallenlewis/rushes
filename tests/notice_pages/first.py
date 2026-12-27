"""Labelled drawn web pages with and without consent notices, first set."""

PAGES: list[dict] = [
    {
        "name": "boots-bottom-bar",
        "lang": "en",
        "html": """<style>body{margin:0;font:16px/1.5 Georgia,serif;color:#222}header{display:flex;gap:24px;align-items:center;padding:14px 28px;border-bottom:1px solid #ddd}header b{font-size:22px;margin-right:auto}main{max-width:900px;margin:auto;padding:24px}.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:18px}.card{border:1px solid #e3e3e3;padding:14px}#cookie-bar{position:fixed;left:0;right:0;bottom:0;background:#1f2a33;color:#fff;padding:14px 28px;display:flex;gap:16px;align-items:center}#cookie-bar button{padding:8px 18px}</style>
<header><b>Harbour Boots</b><a href="#w">Women</a><a href="#m">Men</a><a href="#c">Care kits</a><a href="#b">Basket (2)</a></header>
<main><h1>Winter boots, resoled for life</h1>
<p>Every pair leaves our workshop with a stitched welt, so a cobbler can replace the sole as often as you wear it out.</p>
<p>Not sure about your size? Measure your foot in the evening and choose the longer of the two numbers.</p>
<div class="grid"><div class="card"><h3>Quayside Chelsea</h3><p>Oiled leather, £148</p></div><div class="card"><h3>Mudlark Lace-up</h3><p>Waxed suede, £162</p></div><div class="card"><h3>Slipway Wellie</h3><p>Natural rubber, £64</p></div></div>
<p>Free returns within 60 days</p></main>
<div id="cookie-bar"><span>We use cookies to improve your experience.</span><a href="#p" style="color:#9cf">Cookie policy</a><button>Accept</button><button>Decline</button></div>""",
        "gone": ["We use cookies to improve", "Cookie policy", "Decline"],
        "keep": ["Harbour Boots", "Basket (2)", "Slipway Wellie", "Free returns within 60 days"],
        "unsure": False,
    },
    {
        "name": "estuary-herald-overlay",
        "lang": "en",
        "html": """<style>body{margin:0;font:17px/1.55 'Times New Roman',serif}.mast{text-align:center;border-bottom:3px double #000;padding:12px}.mast h2{font-size:38px;margin:0}.nav a{margin:0 10px;color:#000}article{max-width:680px;margin:20px auto;padding:0 16px}.ov{position:fixed;inset:0;background:rgba(0,0,0,.65);display:flex;align-items:center;justify-content:center;z-index:9999}.box{background:#fff;max-width:620px;padding:28px;font:14px/1.5 Arial,sans-serif;border-radius:6px}.box h2{margin-top:0}.row{display:flex;gap:10px;justify-content:flex-end}.row button{padding:10px 20px}</style>
<div class="mast"><h2>The Estuary Herald</h2><div class="nav"><a href="#">News</a><a href="#">Tides</a><a href="#">Letters</a></div></div>
<article><h1>Ferry to run all winter after council vote</h1><p>The small passenger ferry between the two banks will keep its hourly timetable until April, councillors decided on Tuesday night.</p><p>Residents of the east bank had collected more than nine hundred signatures against the planned winter pause.</p><p>The skipper said she was relieved, and a little surprised by the margin.</p></article>
<div class="ov"><div class="box" role="dialog" aria-modal="true"><h2>We value your privacy</h2><p>We and our 214 partners store and/or access information on a device, such as unique identifiers in cookies, to process personal data. You may accept or manage your choices by clicking below, including your right to object where legitimate interest is used. These choices will be signalled to our partners and will not affect browsing data.</p><p><b>We and our partners process data to provide:</b> Use precise geolocation data. Actively scan device characteristics for identification. Personalised advertising and content, advertising and content measurement, audience research and services development.</p><p><a href="#v">List of Partners (vendors)</a></p><div class="row"><button>More options</button><button>Disagree</button><button style="background:#0a58ca;color:#fff">Agree</button></div></div></div>""",
        "gone": ["We value your privacy", "We and our 214 partners", "List of Partners", "More options"],
        "keep": ["The Estuary Herald", "Ferry to run all winter", "nine hundred signatures", "a little surprised"],
        "unsure": False,
    },
    {
        "name": "tern-desk-docs-corner",
        "lang": "en",
        "html": """<div style="display:flex;font:15px/1.6 system-ui,sans-serif"><nav style="width:210px;padding:20px;background:#f6f7f9;min-height:640px"><strong>Tern Desk Docs</strong><p><a href="#a">Install</a></p><p><a href="#b">First ticket</a></p><p><a href="#c">Webhooks</a></p><p><a href="#d">Release notes</a></p></nav><main style="padding:20px 36px;max-width:700px"><h1>Send your first ticket</h1><p>A ticket needs a subject, a queue and at least one message. Everything else is filled in with the defaults of your workspace.</p><pre style="background:#11161c;color:#d6e2ee;padding:14px">tern ticket create --queue support --subject "Printer on fire"</pre><p>The command prints the number of the new ticket. Keep it if you want to add a reply later on.</p><p>Next page: Webhooks and retries</p></main></div>
<div style="position:fixed;right:20px;bottom:20px;width:290px;background:#fff;border:1px solid #ccd;border-radius:10px;box-shadow:0 6px 24px rgba(0,0,0,.18);padding:16px;font:14px/1.45 system-ui,sans-serif"><div>This site uses cookies for analytics. No data is sold.</div><div style="margin-top:10px"><a href="#ok" style="background:#234;color:#fff;padding:6px 14px;border-radius:6px;text-decoration:none">Fine by me</a> <a href="#no" style="margin-left:10px">No thanks</a></div></div>""",
        "gone": ["This site uses cookies", "Fine by me", "No thanks"],
        "keep": ["Tern Desk Docs", "Release notes", "Send your first ticket", "Webhooks and retries"],
        "unsure": False,
    },
    {
        "name": "grundschule-hinweis-oben",
        "lang": "de",
        "html": """<style>body{margin:0;font:16px/1.5 Verdana,sans-serif}.cookie-hinweis{background:#fff4c2;border-bottom:1px solid #d8c36a;padding:10px 20px;font-size:14px}.kopf{background:#2f6b3c;color:#fff;padding:18px 20px}.kopf a{color:#fff;margin-right:16px}.inhalt{padding:20px;max-width:760px}</style>
<div class="cookie-hinweis">Diese Website verwendet Cookies. Wenn Sie die Website weiter nutzen, stimmen Sie der Verwendung von Cookies zu. <a href="#ds">Mehr erfahren</a> <button>Verstanden</button></div>
<div class="kopf"><h2>Grundschule am Lindenhang</h2><a href="#1">Startseite</a><a href="#2">Kollegium</a><a href="#3">Ganztag</a><a href="#4">Termine</a></div>
<div class="inhalt"><h1>Anmeldung der Schulanfänger</h1><p>Liebe Eltern, die Anmeldung für das kommende Schuljahr findet in der zweiten Oktoberwoche im Sekretariat statt.</p><p>Bitte bringen Sie die Geburtsurkunde und den Impfpass Ihres Kindes mit. Ihr Kind darf Sie gern begleiten.</p><p>Das Sekretariat ist montags bis donnerstags von 7.30 bis 13 Uhr besetzt.</p></div>
<div style="border-top:1px solid #ccc;padding:12px 20px"><a href="#i">Impressum</a> · <a href="#d">Datenschutz</a></div>""",
        "gone": ["Diese Website verwendet Cookies", "Mehr erfahren", "Verstanden"],
        "keep": ["Grundschule am Lindenhang", "Startseite", "Anmeldung der Schulanfänger", "Impressum"],
        "unsure": False,
    },
    {
        "name": "teekontor-dialog",
        "lang": "de",
        "html": """<style>body{margin:0;font:16px/1.5 sans-serif;background:#faf7f1}.top{display:flex;justify-content:space-between;padding:16px 30px;background:#fff}.prod{display:flex;gap:20px;padding:20px 30px}.prod div{background:#fff;padding:16px;flex:1}dialog{position:fixed;top:60px;width:520px;border:0;border-radius:8px;padding:24px;box-shadow:0 0 0 2000px rgba(0,0,0,.5)}dialog label{display:inline-block;margin:0 14px 10px 0}dialog button{padding:10px 14px;margin:4px}</style>
<div class="top"><strong>Teekontor Nebelufer</strong><span>Schwarztee | Grüntee | Kräuter | Warenkorb 0,00 €</span></div>
<div style="padding:10px 30px"><h1>Neue Ernte aus dem Hochland</h1><p>Die ersten Kisten der Frühjahrspflückung sind eingetroffen: hell in der Tasse, mit einer feinen Note von Aprikose.</p><p>Ab 39 Euro liefern wir innerhalb Deutschlands versandkostenfrei.</p></div>
<div class="prod"><div><h3>Bergnebel No. 4</h3><p>100 g, 8,90 €</p></div><div><h3>Friesenmorgen</h3><p>250 g, 11,50 €</p></div></div>
<dialog open><h2>Ihre Privatsphäre ist uns wichtig</h2><p>Wir nutzen Cookies und ähnliche Technologien auf unserer Website. Einige von ihnen sind essenziell, während andere uns helfen, diese Website und Ihre Erfahrung zu verbessern. Sie können Ihre Auswahl jederzeit unter Einstellungen widerrufen oder anpassen.</p><label><input type="checkbox" checked disabled> Essenziell</label><label><input type="checkbox"> Statistiken</label><label><input type="checkbox"> Externe Medien</label><div><button>Alle akzeptieren</button><button>Auswahl speichern</button><button>Nur essenzielle Cookies</button></div></dialog>""",
        "gone": ["Ihre Privatsphäre ist uns wichtig", "Externe Medien", "Alle akzeptieren", "Auswahl speichern"],
        "keep": ["Teekontor Nebelufer", "Neue Ernte aus dem Hochland", "Friesenmorgen", "versandkostenfrei"],
        "unsure": False,
    },
    {
        "name": "musee-du-phare",
        "lang": "fr",
        "html": """<style>body{margin:0;font-family:Garamond,serif;font-size:18px}nav{background:#10243a;color:#fff;padding:16px 32px}nav a{color:#fff;margin-left:20px}section{padding:24px 32px;max-width:820px}#gestion-temoins{position:fixed;bottom:0;width:100%;box-sizing:border-box;background:#fff;border-top:4px solid #10243a;padding:20px 32px;font:14px/1.5 Arial}#gestion-temoins button{padding:10px 16px;margin-right:8px;background:#10243a;color:#fff;border:0}</style>
<nav>Musée du Vieux Phare <a href="#e">Expositions</a><a href="#b">Billetterie</a><a href="#a">Venir au musée</a></nav>
<section><h1>Lumières sur la côte</h1><p>Jusqu'au 3 mars, l'exposition rassemble quarante lanternes marines prêtées par des collectionneurs de la région.</p><p>Une visite commentée est proposée chaque dimanche à 15 heures, sans réservation, dans la limite des places disponibles.</p><p>Plein tarif 7 €, tarif réduit 4 €</p></section>
<div id="gestion-temoins"><strong>Gestion des cookies</strong><p>Avec votre accord, nous utilisons des cookies ou technologies similaires pour stocker et accéder à des informations personnelles comme votre visite sur ce site. Vous pouvez retirer votre consentement à tout moment en cliquant sur « En savoir plus » ou dans notre politique de confidentialité.</p><button>Tout accepter</button><button>Tout refuser</button><button>Personnaliser mes choix</button></div>""",
        "gone": ["Gestion des cookies", "Avec votre accord", "Tout refuser", "Personnaliser mes choix"],
        "keep": ["Musée du Vieux Phare", "Billetterie", "Lumières sur la côte", "Plein tarif 7 €"],
        "unsure": False,
    },
    {
        "name": "carnet-de-marche-sticky",
        "lang": "fr",
        "html": """<div style="max-width:660px;margin:0 auto;font:17px/1.6 Georgia,serif"><h2 style="font-weight:normal">Carnet de marche</h2><p style="color:#777">Le blog d'une randonneuse lente</p><h1>Trois jours sur le plateau</h1><p>Je suis partie un mardi, avec un sac trop lourd et une carte trop ancienne. La pluie m'a rattrapée avant le premier col.</p><p>Au refuge, la gardienne m'a servi une soupe d'orties et m'a montré le raccourci que personne n'indique.</p><p>Le lendemain, le brouillard s'est levé d'un coup, et j'ai vu toute la vallée.</p><p><a href="#s">Article suivant : bien choisir ses chaussettes</a></p><h3>2 commentaires</h3><p>« Merci pour ce récit, j'y retourne au printemps. »</p></div>
<div style="position:sticky;bottom:0;background:#eee;color:#333;padding:12px;text-align:center;font:14px Arial">En poursuivant votre navigation sur ce site, vous acceptez l'utilisation de cookies à des fins de mesure d'audience. <a href="#plus">En savoir plus</a> <a href="#ok" style="background:#555;color:#fff;padding:4px 14px;text-decoration:none">OK</a></div>""",
        "gone": ["En poursuivant votre navigation", "En savoir plus"],
        "keep": ["Carnet de marche", "Trois jours sur le plateau", "bien choisir ses chaussettes", "2 commentaires"],
        "unsure": False,
    },
    {
        "name": "ayuntamiento-sticky-top",
        "lang": "es",
        "html": """<style>body{margin:0;font:16px/1.5 Arial}.aviso-legal-ck{position:sticky;top:0;background:#333;color:#fff;padding:12px 24px;font-size:14px}.aviso-legal-ck a{color:#ffd54a}.cab{padding:20px 24px;border-bottom:5px solid #9b1c1c}.cols{display:grid;grid-template-columns:200px 1fr;gap:24px;padding:24px}</style>
<div class="aviso-legal-ck">Utilizamos cookies propias y de terceros para obtener datos estadísticos de la navegación de nuestros usuarios. Si continúa navegando, consideramos que acepta su uso. <a href="#ck">Más información</a> · <a href="#x">Aceptar y cerrar</a></div>
<div class="cab"><h2>Ayuntamiento de Valdearroyo</h2></div>
<div class="cols"><ul><li>Sede electrónica</li><li>Padrón municipal</li><li>Tablón de anuncios</li></ul><div><h1>Corte de agua en la calle del Molino</h1><p>El jueves se interrumpirá el suministro entre las 9 y las 13 horas por obras de renovación de la red.</p><p>Se recomienda a los vecinos que guarden agua para las necesidades básicas. El colegio y el centro de salud no se verán afectados.</p><p>Horario de atención: lunes a viernes, de 9 a 14 h</p></div></div>""",
        "gone": ["Utilizamos cookies propias", "Más información", "Aceptar y cerrar"],
        "keep": ["Ayuntamiento de Valdearroyo", "Sede electrónica", "Corte de agua", "Horario de atención"],
        "unsure": False,
    },
    {
        "name": "diario-ribera-muro",
        "lang": "es",
        "html": """<style>body{margin:0;font:18px/1.5 Georgia}.fondo{position:fixed;top:0;left:0;width:100vw;height:100vh;background:#000a;z-index:50}.panel{position:fixed;z-index:51;left:50%;top:50%;transform:translate(-50%,-50%);width:560px;background:#fff;padding:26px;font:14px/1.5 Arial}.panel h3{margin-top:0;font-size:20px}.b{display:block;width:100%;padding:12px;margin-top:8px}</style>
<div style="padding:12px 24px;border-bottom:1px solid #000"><b style="font-size:34px">Diario de la Ribera</b> <span>Local · Deportes · Cultura · Opinión</span></div>
<div style="max-width:700px;margin:20px auto"><h1>La vendimia se adelanta dos semanas</h1><p>El calor de agosto ha obligado a las bodegas de la comarca a empezar la recogida antes de lo previsto.</p><p>Los agricultores esperan una cosecha corta, pero de buena calidad, según la cooperativa.</p></div>
<div class="fondo"></div>
<div class="panel"><h3>Tu privacidad es importante para nosotros</h3><p>Nosotros y nuestros socios almacenamos o accedemos a información en un dispositivo, tales como cookies, y procesamos datos personales para anuncios y contenido personalizados, medición de anuncios y del contenido e información sobre el público. Con su permiso, podemos utilizar datos de localización geográfica precisa. Puede cambiar sus preferencias en cualquier momento al volver a este sitio web.</p><button class="b">ACEPTO</button><button class="b">NO ACEPTO</button><a href="#mas">Ver nuestros socios</a></div>""",
        "gone": ["Tu privacidad es importante", "Nosotros y nuestros socios almacenamos", "NO ACEPTO", "Ver nuestros socios"],
        "keep": ["Diario de la Ribera", "La vendimia se adelanta", "una cosecha corta"],
        "unsure": False,
    },
    {
        "name": "forno-croce-chiusura",
        "lang": "it",
        "html": """<style>body{margin:0;background:#fdf6ec;font:17px/1.5 'Trebuchet MS',sans-serif}.testa{text-align:center;padding:26px}.listino{max-width:640px;margin:auto}.listino td{padding:6px 14px;border-bottom:1px dotted #b98}.nb{position:fixed;left:12px;right:12px;bottom:12px;background:#5b3a21;color:#fff;padding:12px 44px 12px 16px;border-radius:4px;font-size:14px}.nb a{color:#ffdca8}.nb .x{position:absolute;right:14px;top:8px;font-size:20px;text-decoration:none}</style>
<div class="testa"><h1>Forno Tre Spighe</h1><p>Pane a lievitazione naturale dal 1962</p></div>
<div class="listino"><p>Ogni mattina sforniamo dalle sei. Il pane di segale si trova solo il mercoledì e il sabato.</p><table><tr><td>Pagnotta di grano duro</td><td>4,20 €/kg</td></tr><tr><td>Focaccia con cipolla</td><td>12,00 €/kg</td></tr><tr><td>Biscotti al vino</td><td>9,50 €/kg</td></tr></table><p>Per le torte su ordinazione vi chiediamo due giorni di preavviso.</p><p>Chiuso il lunedì</p></div>
<div class="nb">Questo sito utilizza cookie tecnici e di terze parti. Chiudendo questo banner acconsenti al loro uso. <a href="#info">Informativa estesa</a><a class="x" href="#close">×</a></div>""",
        "gone": ["Questo sito utilizza cookie", "Informativa estesa", "Chiudendo questo banner"],
        "keep": ["Forno Tre Spighe", "Biscotti al vino", "Chiuso il lunedì"],
        "unsure": False,
    },
    {
        "name": "app-mare-canto",
        "lang": "pt",
        "html": """<style>body{margin:0;font:16px/1.6 system-ui;color:#13304a}.hero{background:linear-gradient(#d9f0ff,#fff);padding:60px 40px;text-align:center}.hero a.cta{background:#0b6fb8;color:#fff;padding:12px 26px;border-radius:24px;text-decoration:none}.feat{display:flex;gap:24px;padding:24px 40px}.feat div{flex:1}</style>
<div class="hero"><svg width="48" height="48"><circle cx="24" cy="24" r="20" fill="#0b6fb8"/><path d="M8 28q8-8 16 0t16 0" stroke="#fff" stroke-width="3" fill="none"/></svg><h1>Maré na Mão</h1><p>As marés, o vento e a ondulação da sua praia, sempre no bolso.</p><a class="cta" href="#d">Descarregar a aplicação</a></div>
<div class="feat"><div><h3>Alertas de vento</h3><p>Receba um aviso quando a rajada passar o limite que escolheu.</p></div><div><h3>Funciona sem rede</h3><p>Guarde sete dias de previsões antes de sair do porto.</p></div></div>
<div role="dialog" aria-label="Aviso" style="position:fixed;left:24px;bottom:24px;width:340px;background:#fff;border:1px solid #bcd;padding:18px;border-radius:12px"><h4 style="margin:0">Respeitamos a sua privacidade</h4><p style="font-size:14px">Utilizamos cookies para analisar o tráfego e personalizar conteúdos. Pode aceitar todos, rejeitar os não essenciais ou definir as suas preferências.</p><button>Aceitar todos</button> <button>Rejeitar</button> <a href="#pref">Preferências</a></div>""",
        "gone": ["Respeitamos a sua privacidade", "Utilizamos cookies para analisar", "Aceitar todos", "Rejeitar"],
        "keep": ["Maré na Mão", "Descarregar a aplicação", "Alertas de vento", "Funciona sem rede"],
        "unsure": False,
    },
    {
        "name": "polderbode-wrappers",
        "lang": "nl",
        "html": """<style>body{margin:0;font:16px/1.5 Arial}.site-header{background:#c8102e;color:#fff;padding:14px 24px;font-size:28px}.lijst{max-width:760px;margin:20px auto}.lijst article{border-bottom:1px solid #ddd}</style>
<div id="app"><div class="layout"><div class="site-header">De Polderbode</div><div class="lijst"><h1>Nieuws van vandaag</h1><article><h2>Brug bij de sluis weken dicht</h2><p>Fietsers moeten tot eind mei omrijden via de Kerkdijk. Dat kost ongeveer tien minuten extra.</p></article><article><h2>Ooievaars terug op het dak van de school</h2><p>Het paar broedt dit jaar voor de vierde keer op dezelfde schoorsteen.</p></article><p>Weer: bewolkt, 11 graden</p></div></div>
<div class="layer-root"><div class="layer"><div class="layer-inner" style="position:fixed;bottom:0;left:0;right:0;z-index:900;background:#fff;box-shadow:0 -4px 20px #0004"><div style="max-width:960px;margin:auto;padding:20px"><div><div><h3>Jouw keuze voor cookies</h3></div><div><p>De Polderbode-site en derde partijen plaatsen cookies om de site goed te laten werken, het gebruik te meten en advertenties te tonen die bij je passen. Klik op akkoord als je dit goed vindt. Wil je niet alle soorten toestaan? Kies dan voor instellen.</p></div><div><div><button>Akkoord</button></div><div><button>Zelf instellen</button></div><div><a href="#cs">Lees ons cookiebeleid</a></div></div></div></div></div></div></div></div>""",
        "gone": ["Jouw keuze voor cookies", "derde partijen plaatsen cookies", "Zelf instellen", "Lees ons cookiebeleid"],
        "keep": ["Nieuws van vandaag", "Brug bij de sluis", "Ooievaars terug", "Weer: bewolkt"],
        "unsure": False,
    },
    {
        "name": "kommun-kakor",
        "lang": "sv",
        "html": """<style>body{margin:0;font:17px/1.5 'Segoe UI',sans-serif}.topp{background:#fff;border-bottom:6px solid #00578a;padding:16px 28px}.puff{display:inline-block;width:200px;background:#eaf3f8;padding:14px;margin:6px}.ck{position:fixed;bottom:0;left:0;right:0;background:#00344f;color:#fff;padding:18px 28px}.ck button{padding:8px 16px;margin-right:10px}</style>
<div class="topp"><strong>Björkviks kommun</strong> &nbsp; <a href="#s">Sök</a> &nbsp; <a href="#l">Lättläst</a></div>
<div style="padding:20px 28px"><h1>Välkommen till kommunen</h1><p>Här hittar du e-tjänster, blanketter och aktuell information om vägarbeten och snöröjning.</p><p>Biblioteket har extra öppet under höstlovet, med sagostund varje förmiddag.</p><div class="puff">Förskola och skola</div><div class="puff">Bygga och bo</div><div class="puff">Avfall och återvinning</div></div>
<div class="ck"><p>Vi använder kakor (cookies) för att webbplatsen ska fungera på ett bra sätt för dig. Du kan välja om du vill godkänna alla eller bara nödvändiga.</p><button>Godkänn alla kakor</button><button>Bara nödvändiga</button><a style="color:#fff" href="#k">Läs mer om kakor</a></div>""",
        "gone": ["Vi använder kakor", "Godkänn alla kakor", "Bara nödvändiga", "Läs mer om kakor"],
        "keep": ["Björkviks kommun", "Välkommen till kommunen", "Avfall och återvinning", "extra öppet under höstlovet"],
        "unsure": False,
    },
    {
        "name": "skibsmuseum-samtykke",
        "lang": "da",
        "html": """<style>body{margin:0;font:16px/1.55 Helvetica,Arial}.m{padding:20px 40px;max-width:800px}.skygge{position:fixed;inset:0;background:rgba(20,30,40,.7)}.samtykke{position:absolute;left:0;right:0;top:80px;margin:auto;width:600px;background:#fff;padding:24px;border-radius:4px}.samtykke fieldset{border:1px solid #ccc;display:flex;gap:18px}</style>
<div class="m"><p><b>Skibsmuseet på Kajen</b> – Besøg os – Skoletjeneste – Butik</p><h1>Kom om bord på fyrskibet</h1><p>Det gamle fyrskib er åbent for gæster fra påske til efterårsferien. Børn kan prøve at ringe med tågeklokken.</p><p>I maskinrummet fortæller tidligere søfolk om livet til søs, når vejret var hårdt.</p><p>Åbent alle dage undtagen mandag</p></div>
<div class="skygge"><div class="samtykke"><h2>Denne hjemmeside bruger cookies</h2><p>Vi bruger cookies til at tilpasse vores indhold og annoncer, til at vise dig funktioner til sociale medier og til at analysere vores trafik. Vi deler også oplysninger om din brug af vores hjemmeside med vores partnere inden for sociale medier, annonceringspartnere og analysepartnere.</p><fieldset><label><input type="checkbox" checked disabled>Nødvendige</label><label><input type="checkbox">Præferencer</label><label><input type="checkbox">Statistik</label><label><input type="checkbox">Marketing</label></fieldset><p><button>Tillad valgte</button> <button>Tillad alle</button> <a href="#d">Vis detaljer</a></p></div></div>""",
        "gone": ["Denne hjemmeside bruger cookies", "Præferencer", "Tillad valgte", "Vis detaljer"],
        "keep": ["Skibsmuseet på Kajen", "Kom om bord på fyrskibet", "ringe med tågeklokken", "undtagen mandag"],
        "unsure": False,
    },
    {
        "name": "koulu-evasteet-lopussa",
        "lang": "fi",
        "html": """<style>body{margin:16px 30px;font:16px/1.5 Arial}.evasteilmoitus{border:1px solid #888;background:#f2f2f2;padding:12px;margin-top:20px}</style>
<h2>Koivurannan koulu</h2><p><a href="#a">Etusivu</a> | <a href="#b">Lukujärjestykset</a> | <a href="#c">Ruokalista</a></p>
<h1>Syysretki luontopolulle</h1><p>Neljännet luokat lähtevät retkelle torstaina kello yhdeksän. Mukaan tarvitaan säänmukaiset vaatteet ja omat eväät.</p><p>Retkeltä palataan koululle ennen kello yhtä, joten iltapäiväkerho toimii normaalisti.</p><p>Koulun kanslia palvelee arkisin 8–14</p>
<div class="evasteilmoitus">Sivustolla käytetään evästeitä. Jatkamalla sivuston käyttöä hyväksyt evästeiden käytön. <a href="#t">Tietosuojaseloste</a> <button>Selvä</button></div>""",
        "gone": ["Sivustolla käytetään evästeitä", "Tietosuojaseloste", "Selvä"],
        "keep": ["Koivurannan koulu", "Ruokalista", "Syysretki luontopolulle", "Koulun kanslia palvelee"],
        "unsure": False,
    },
    {
        "name": "rowery-input-przyciski",
        "lang": "pl",
        "html": """<style>body{margin:0;font:15px/1.5 Tahoma,sans-serif}.gora{display:flex;justify-content:space-between;background:#ffd400;padding:14px 26px}.oferta{display:grid;grid-template-columns:1fr 1fr;gap:16px;padding:0 26px}.oferta div{border:1px solid #ccc;padding:12px}</style>
<div class="gora"><b>Rowery Pod Dębem</b><span>Miejskie · Górskie · Serwis · Koszyk (0)</span></div>
<div style="padding:10px 26px"><h1>Przegląd przed sezonem</h1><p>Do końca marca regulujemy hamulce i przerzutki w cenie 89 zł. Rower oddajemy następnego dnia.</p><p>Możesz też zamówić odbiór spod domu na terenie całego miasta.</p></div>
<div class="oferta"><div><h3>Miejski Wróbel 3</h3><p>1 899 zł</p></div><div><h3>Trekking Czapla</h3><p>2 450 zł</p></div></div>
<form style="position:fixed;bottom:0;left:0;right:0;background:#fff;border-top:2px solid #333;padding:16px 26px;margin:0"><p style="margin:0 0 8px">Nasz sklep używa plików cookies w celu realizacji zamówień, prowadzenia statystyk oraz wyświetlania dopasowanych reklam. Możesz zaakceptować wszystkie pliki albo dostosować swoje zgody. Szczegóły znajdziesz w <a href="#pp">polityce prywatności</a>.</p><input type="submit" value="Akceptuję wszystkie"> <input type="button" value="Dostosuj zgody"> <input type="button" value="Odrzuć"></form>""",
        "gone": ["Nasz sklep używa plików cookies", "polityce prywatności"],
        "keep": ["Rowery Pod Dębem", "Koszyk (0)", "Przegląd przed sezonem", "Trekking Czapla"],
        "unsure": False,
    },
    {
        "name": "utsuwa-shop-bar",
        "lang": "ja",
        "html": """<style>body{margin:0;font:15px/1.8 'Hiragino Sans','Noto Sans CJK JP',sans-serif;color:#333}.h{display:flex;justify-content:space-between;padding:16px 32px;border-bottom:1px solid #ddd}.l{display:flex;gap:16px;padding:0 32px}.l div{flex:1;background:#f5f2ec;padding:14px}#ck{position:fixed;bottom:0;left:0;width:100%;box-sizing:border-box;background:rgba(40,40,40,.93);color:#fff;padding:14px 32px;display:flex;align-items:center;gap:20px}</style>
<div class="h"><b>うつわ 月の浜</b><span>商品一覧　ご利用ガイド　カート（1）</span></div>
<div style="padding:12px 32px"><h1>秋の新作が入荷しました</h1><p>土の表情を残した湯のみと、ひとまわり大きな飯碗です。ひとつずつ手作りのため、色合いが少しずつ異なります。</p><p>ご注文から三日以内に、丁寧に梱包してお届けします。</p></div>
<div class="l"><div>灰釉の湯のみ　2,800円</div><div>粉引の飯碗　3,600円</div></div>
<div id="ck"><span>当サイトでは、利便性の向上とアクセス解析のためにクッキーを使用しています。サイトの閲覧を続けることで、クッキーの使用に同意したものとみなされます。詳しくは<a href="#p" style="color:#fff">プライバシーポリシー</a>をご覧ください。</span><button>同意する</button></div>""",
        "gone": ["当サイトでは", "プライバシーポリシー", "同意する"],
        "keep": ["うつわ 月の浜", "秋の新作が入荷しました", "灰釉の湯のみ", "丁寧に梱包して"],
        "unsure": False,
    },
    {
        "name": "akhbar-almina-rtl",
        "lang": "ar",
        "html": """<div dir="rtl" style="font:18px/1.8 'Noto Naskh Arabic',Tahoma,serif"><div style="border-bottom:4px solid #0a6b52;padding:12px 28px"><b style="font-size:30px">أخبار الميناء</b> &nbsp; <a href="#1">محليات</a> &nbsp; <a href="#2">اقتصاد</a> &nbsp; <a href="#3">رياضة</a></div>
<div style="max-width:720px;margin:auto;padding:16px"><h1>افتتاح سوق السمك الجديد</h1><p>افتتحت البلدية صباح أمس سوق السمك الجديد بعد عامين من أعمال البناء، ويضم السوق ستين متجراً ومواقف للسيارات.</p><p>وقال أحد الصيادين إن المكان أنظف وأوسع، لكنه تمنى أن تنخفض الإيجارات في السنة الأولى.</p><p>حالة الطقس: صحو، ٢٤ درجة</p></div>
<div style="position:fixed;bottom:0;right:0;left:0;background:#0a3d30;color:#fff;padding:16px 28px;font-size:15px">نستخدم ملفات تعريف الارتباط لتحسين تجربتك وتحليل حركة الزيارات على موقعنا. بالنقر على «قبول الكل» فإنك توافق على استخدامها. <a href="#s" style="color:#bfe">إعدادات الملفات</a> <button>قبول</button> <button>رفض الكل</button></div></div>""",
        "gone": ["نستخدم ملفات تعريف الارتباط", "إعدادات الملفات", "رفض الكل"],
        "keep": ["أخبار الميناء", "افتتاح سوق السمك الجديد", "أحد الصيادين", "حالة الطقس"],
        "unsure": False,
    },
    {
        "name": "bay-notes-shadow",
        "lang": "en",
        "html": """<style>body{margin:0;font:17px/1.6 system-ui,sans-serif}.hd{display:flex;justify-content:space-between;padding:18px 40px}.hero{padding:40px;background:#eef6f3}.two{display:grid;grid-template-columns:1fr 1fr;gap:30px;padding:30px 40px}</style>
<div class="hd"><b>Bay Notes</b><span>Features &nbsp; Pricing &nbsp; Sign in</span></div>
<div class="hero"><h1>Notes that stay where you left them</h1><p>Write on the train, finish at your desk. Your notebooks are kept in plain text and copied to every device you own.</p><button>Start a free notebook</button></div>
<div class="two"><div><h3>Offline first</h3><p>Nothing breaks when the signal does. Changes are merged when you are back.</p></div><div><h3>Leave any time</h3><p>Export everything as a zip of text files with one click.</p></div></div>
<div id="privacy-root"><template shadowrootmode="open"><style>.w{position:fixed;left:0;right:0;bottom:0;background:#fff;border-top:1px solid #aaa;padding:20px 40px;font:14px/1.5 sans-serif}button{padding:9px 16px;margin-right:8px}</style><div class="w"><h2>Your cookie choices</h2><p>We use essential cookies to make our site work. With your consent, we may also use non-essential cookies to improve user experience and analyse website traffic. By clicking “Accept all”, you agree to our website's cookie use as described in our policy.</p><button>Accept all cookies</button><button>Only essential</button><button>Cookie settings</button></div></template></div>""",
        "gone": ["Your cookie choices", "We use essential cookies", "Only essential", "Cookie settings"],
        "keep": ["Bay Notes", "Notes that stay where", "Start a free notebook", "Leave any time"],
        "unsure": False,
    },
    {
        "name": "header-with-notice-inside",
        "lang": "en",
        "html": """<style>body{margin:0;font:16px/1.5 Arial}header.site{background:#fff;border-bottom:1px solid #ccc}.r1{display:flex;gap:20px;padding:14px 24px;align-items:center}.r1 .sp{margin-left:auto}.msg{background:#e9eef2;padding:10px 24px;font-size:13px}.r2{background:#234b3a;padding:10px 24px}.r2 a{color:#fff;margin-right:18px}main{padding:20px 24px;max-width:820px}</style>
<header class="site"><div class="r1"><strong>Fern &amp; Kettle Homewares</strong><input placeholder="Search the shop" class="sp"><a href="#cart">Your cart: 3 items</a></div><div class="msg">We use cookies to remember your cart and to see which pages are popular. <a href="#cp">Read more</a> <button>Got it</button></div><div class="r2"><a href="#">Kitchen</a><a href="#">Garden</a><a href="#">Lighting</a><a href="#">Last chance</a></div></header>
<main><h1>Enamel is back</h1><p>Our enamel pans went out of stock in June, and we have not heard the end of it since. The new batch is slightly heavier and comes in four colours.</p><p>They work on gas, electric and induction hobs, and they go in the oven without the lid.</p><p>Milk pan, 1.2 litres, £24</p></main>""",
        "gone": ["We use cookies to remember", "Read more", "Got it"],
        "keep": ["Kettle Homewares", "Your cart: 3 items", "Last chance", "Enamel is back", "Milk pan"],
        "unsure": False,
    },
    {
        "name": "knihovna-paticka",
        "lang": "cs",
        "html": """<style>body{margin:0;font:16px/1.5 'Open Sans',sans-serif}.obsah{padding:20px 30px;max-width:800px}footer{background:#2b2b38;color:#ddd;padding:24px 30px;font-size:14px}footer a{color:#fff}footer .sl{display:flex;gap:40px}footer .lista{background:#fff;color:#222;padding:12px;margin:16px 0}footer .lista a{color:#06c}</style>
<div class="obsah"><h2>Městská knihovna Podlesí</h2><h1>Noc s knihou</h1><p>V pátek večer zůstane knihovna otevřená až do půlnoci. Děti si mohou přinést spacák a oblíbenou knížku.</p><p>Od osmi hodin čteme pohádky, po desáté následuje stezka odvahy mezi regály.</p></div>
<footer><div class="sl"><div><b>Otevírací doba</b><br>Po–Čt 9–18<br>Pá 9–15</div><div><b>Služby</b><br><a href="#r">Rezervace knih</a><br><a href="#v">Čtenářský průkaz</a></div></div><div class="lista">Tento web používá k poskytování služeb a analýze návštěvnosti soubory cookie. Používáním tohoto webu s tím souhlasíte. <a href="#vi">Další informace</a> <button>Rozumím</button></div><div>Provozuje město Podlesí · <a href="#pr">Prohlášení o přístupnosti</a></div></footer>""",
        "gone": ["Tento web používá", "Další informace", "Rozumím"],
        "keep": ["Noc s knihou", "Otevírací doba", "Čtenářský průkaz", "Provozuje město Podlesí", "Prohlášení o přístupnosti"],
        "unsure": False,
    },
    {
        "name": "remont-chasov-sosedi",
        "lang": "ru",
        "html": """<style>body{margin:0;font:16px/1.5 Arial}.wrap{max-width:900px;margin:auto;padding:16px}.info{display:flex;gap:14px;align-items:stretch}.info>div{flex:1;border:1px solid #cfcfcf;padding:14px}</style>
<div class="wrap"><h2>Мастерская «Старый маятник»</h2><h1>Ремонт настенных и карманных часов</h1><p>Мы восстанавливаем механизмы, которым больше ста лет, и сами вытачиваем недостающие детали.</p><p>Диагностика бесплатна, если вы соглашаетесь на ремонт. Обычно работа занимает от одной до трёх недель.</p>
<div class="info"><div><b>Часы работы</b><p>Вт–Сб с 10 до 19</p></div><div><p>Мы используем файлы cookie, чтобы сайт работал лучше. Продолжая пользоваться сайтом, вы соглашаетесь с <a href="#pol">политикой обработки данных</a>.</p><button>Хорошо</button></div><div><b>Как добраться</b><p>Вход со двора, второй этаж</p></div></div>
<p>Подарочные сертификаты на любую сумму</p></div>""",
        "gone": ["Мы используем файлы cookie", "политикой обработки данных", "Хорошо"],
        "keep": ["Старый маятник", "Часы работы", "Как добраться", "Вход со двора", "Подарочные сертификаты"],
        "unsure": False,
    },
    {
        "name": "kkot-dock-chat",
        "lang": "ko",
        "html": """<style>body{margin:0;font:16px/1.7 'Noto Sans KR',sans-serif}.g{padding:16px 32px;border-bottom:1px solid #eee}.c{padding:16px 32px 160px;max-width:760px}.dock{position:fixed;left:0;right:0;bottom:0;padding:12px 32px;display:flex;flex-direction:column;gap:10px;align-items:flex-end}.dock .talk{background:#e85d75;color:#fff;border-radius:22px;padding:10px 20px;text-decoration:none}.dock .n{align-self:stretch;background:#fff;border:1px solid #999;padding:12px 16px;font-size:14px}</style>
<div class="g"><b>봄날 꽃집</b> &nbsp; 꽃다발 &nbsp; 화분 &nbsp; 정기구독</div>
<div class="c"><h1>이번 주의 꽃다발</h1><p>노란 프리지어와 흰 튤립을 함께 묶었습니다. 물을 이틀에 한 번 갈아 주시면 열흘 정도 즐기실 수 있습니다.</p><p>오후 두 시 이전에 주문하시면 당일 배송해 드립니다.</p></div>
<div class="dock"><a class="talk" href="#t">실시간 상담하기</a><div class="n">본 사이트는 서비스 개선과 이용 분석을 위해 쿠키를 사용합니다. 계속 이용하시면 쿠키 사용에 동의하는 것으로 간주됩니다. <a href="#cp">쿠키 정책 보기</a> <button>모두 허용</button> <button>거부</button></div></div>""",
        "gone": ["본 사이트는 서비스 개선과", "쿠키 정책 보기", "모두 허용"],
        "keep": ["실시간 상담하기", "봄날 꽃집", "이번 주의 꽃다발", "당일 배송해"],
        "unsure": False,
    },
    {
        "name": "basket-bar-shared",
        "lang": "en",
        "html": """<style>body{margin:0;font:16px/1.5 Verdana,sans-serif}.page{padding:20px 30px 180px;max-width:780px}.bottom-stack{position:fixed;left:0;right:0;bottom:0}.bottom-stack .sum{background:#fff8dc;border-top:1px solid #cb9;padding:12px 30px;display:flex;justify-content:space-between}.bottom-stack .priv{background:#222;color:#eee;padding:12px 30px;font-size:13px}.bottom-stack .priv a{color:#fff}</style>
<div class="page"><p>Pebble Lane Seeds / Vegetables / Beans</p><h1>Climbing bean ‘Lantern’</h1><p>A tall, generous bean with scarlet flowers. Sow two seeds per cane from the middle of May, when the soil has lost its chill.</p><p>Pick the pods young and often: a plant that is allowed to set seed soon stops flowering.</p><p>35 seeds per packet</p></div>
<div class="bottom-stack"><div class="sum"><span>2 packets in your order, £5.80</span><a href="#go">Go to checkout</a></div><div class="priv">Pebble Lane and selected third parties use cookies or similar technologies for technical purposes and, with your consent, for measurement. You can freely give, deny, or withdraw your consent at any time. <a href="#l">Learn more and customise</a> <button>Reject</button> <button>Accept</button></div></div>""",
        "gone": ["selected third parties use cookies", "Learn more and customise", "Reject"],
        "keep": ["2 packets in your order", "Go to checkout", "35 seeds per packet", "Climbing bean"],
        "unsure": False,
    },
    {
        "name": "cookie-policy-page",
        "lang": "en",
        "html": """<style>body{margin:0;font:16px/1.6 Arial}.wrap{max-width:800px;margin:auto;padding:20px}table{border-collapse:collapse}td,th{border:1px solid #bbb;padding:6px 12px;text-align:left}</style>
<div class="wrap cookie-policy" id="cookie-policy"><p>Larkfield Library Trust</p><h1>Cookie policy</h1><p>This policy explains what cookies are, which ones we use on this website and how you can control them.</p><h2>What are cookies?</h2><p>Cookies are small text files that a website places on your computer or phone when you visit it. They are widely used to make websites work.</p><h2>Cookies we use</h2><table><tr><th>Name</th><th>Purpose</th><th>Expires</th></tr><tr><td>lib_session</td><td>Keeps you signed in to your library account</td><td>When you close the browser</td></tr><tr><td>lib_stats</td><td>Counts visits, without your name</td><td>13 months</td></tr></table><h2>How to refuse cookies</h2><p>You can accept or reject cookies in the settings of your browser. If you block all of them, you will not be able to renew books online.</p><p>Last updated in February</p></div>""",
        "gone": [],
        "keep": [
            "small text files that a website",
            "lib_session",
            "How to refuse cookies",
            "You can accept or reject",
            "Last updated in February",
        ],
        "unsure": False,
    },
    {
        "name": "essay-on-banners",
        "lang": "en",
        "html": """<style>body{margin:0;font:19px/1.6 Georgia}.a{max-width:640px;margin:30px auto;padding:0 16px}blockquote{border:1px solid #999;background:#f4f4f4;padding:16px;font:15px/1.5 Arial}blockquote button{padding:6px 14px}</style>
<div class="a"><p>Slow Interfaces, a design column</p><h1>The box nobody reads</h1><p>Open any site today and you are met by a small wall of text. I collected two hundred of them in a month, and they all sound the same.</p><p>Here is the most typical one, rebuilt from memory:</p><blockquote><b>We care about your privacy</b><br>We use cookies to personalise content and ads. By clicking Accept you consent to all cookies.<br><br><button>Accept all</button> <button>Manage options</button></blockquote><p>Look at what is missing. There is no button to refuse, only a detour, and the detour has eleven switches.</p><p>A fair version would put both answers side by side, in the same colour and the same size.</p></div>""",
        "gone": [],
        "keep": [
            "We care about your privacy",
            "We use cookies to personalise",
            "Manage options",
            "There is no button to refuse",
            "The box nobody reads",
        ],
        "unsure": False,
    },
    {
        "name": "docs-write-a-banner",
        "lang": "en",
        "html": """<style>body{margin:0;font:15px/1.6 system-ui}.sb{float:left;width:180px;padding:20px}.ct{margin-left:220px;padding:20px;max-width:700px}.example{border:1px dashed #889;padding:16px;margin:12px 0}.cookie-banner{background:#20303c;color:#fff;padding:14px}pre{background:#f3f3f3;padding:12px;font-size:13px}</style>
<div class="sb"><b>Plover CSS</b><p>Getting started</p><p>Layout</p><p>Recipes</p></div>
<div class="ct"><h1>Recipe: a consent bar</h1><p>This recipe builds a bar that sits at the lower edge of the window and asks visitors about cookies.</p><h2>Result</h2><div class="example"><div class="cookie-banner" role="region" aria-label="Cookie consent"><p>Example Ltd uses cookies to measure traffic. Is that all right?</p><button>Yes, accept</button> <button>No, reject</button></div></div><h2>Markup</h2><pre>&lt;div class="bar"&gt;
  &lt;p&gt;Your question&lt;/p&gt;
  &lt;button&gt;Yes&lt;/button&gt;
&lt;/div&gt;</pre><p>Give both buttons the same weight. Do not set anything before the visitor has answered.</p></div>""",
        "gone": [],
        "keep": ["Recipe: a consent bar", "Example Ltd uses cookies", "Yes, accept", "Give both buttons the same", "Plover CSS"],
        "unsure": False,
    },
    {
        "name": "component-gallery-dialogs",
        "lang": "en",
        "html": """<style>body{margin:0;font:15px/1.5 sans-serif;background:#f0f2f5}.head{background:#4a3aa7;color:#fff;padding:16px 28px}.demo{background:#fff;margin:18px 28px;padding:18px;border-radius:8px}.specimen{background:#cfd4dc;padding:24px}.card{background:#fff;max-width:380px;padding:18px;border-radius:8px;box-shadow:0 4px 14px #0003}</style>
<div class="head"><b>Shingle UI</b> component gallery, version 4</div>
<div class="demo"><h2>Alert dialog</h2><p>Interrupts the user with one important question.</p><div class="specimen"><div class="card" role="alertdialog"><b>Delete 3 files?</b><p>This cannot be undone.</p><button>Delete</button> <button>Cancel</button></div></div></div>
<div class="demo"><h2>Consent dialog</h2><p>Use it once per visitor, and never on top of another dialog.</p><div class="specimen"><div class="card cookie-consent" role="dialog"><b>This website uses cookies</b><p>Choose which cookies you allow.</p><label><input type="checkbox" checked> Necessary</label> <label><input type="checkbox"> Marketing</label><p><button>Allow all</button> <button>Save selection</button></p></div></div><p>Props: title, categories, onSave</p></div>
<div class="demo"><h2>Toast</h2><p>Disappears by itself after five seconds.</p></div>""",
        "gone": [],
        "keep": [
            "This website uses cookies",
            "Save selection",
            "Delete 3 files?",
            "Props: title, categories",
            "Disappears by itself",
        ],
        "unsure": False,
    },
    {
        "name": "crumb-corner-cookie-bar",
        "lang": "en",
        "html": """<style>body{margin:0;font:17px/1.5 'Trebuchet MS';background:#fff9f2;color:#4a2c17}.t{text-align:center;padding:24px}.menu{max-width:640px;margin:auto}.cookie-banner{position:fixed;bottom:0;left:0;right:0;background:#7b3f1d;color:#fff;padding:14px;text-align:center}.cookie-banner a{color:#ffe0a3}</style>
<div class="t"><h1>Crumb Corner</h1><p>Small-batch cookies, baked before you wake up</p></div>
<div class="menu"><h2>On the tray this week</h2><p>Brown butter and sea salt, rye with dark chocolate, and an oat one that our youngest baker refuses to explain.</p><p>We bake until the tray is empty. On Saturdays that is usually around eleven.</p><p>Mixed box of twelve, $26</p></div>
<div class="cookie-banner">Our cookies are now in three more cafés around town. <a href="#map">Find your nearest cookie</a></div>""",
        "gone": [],
        "keep": ["Our cookies are now in", "Find your nearest cookie", "Crumb Corner", "Mixed box of twelve"],
        "unsure": False,
    },
    {
        "name": "speculaas-recept",
        "lang": "nl",
        "html": """<style>body{margin:0;font:17px/1.6 Georgia}.r{max-width:700px;margin:auto;padding:20px}.cookie-notice{background:#fbeede;border-left:5px solid #c67b2f;padding:12px 16px}</style>
<div class="r"><p>Bakken met Oma Truus</p><h1>Knapperige speculaaskoekjes</h1><p>Deze koekjes zijn het lekkerst als het deeg een nacht in de koelkast heeft gelegen. De kruiden trekken dan goed in.</p><h3>Ingrediënten</h3><ul><li>250 g bloem</li><li>150 g donkere basterdsuiker</li><li>125 g koude boter</li><li>2 eetlepels speculaaskruiden</li></ul><div class="cookie-notice"><b>Let op bij deze koekjes</b><p>Haal ze uit de oven als de randen net bruin worden. Ze worden pas hard als ze afkoelen.</p></div><h3>Bereiding</h3><p>Kneed alles tot een soepel deeg, rol het uit en steek vormpjes uit. Bak ze twintig minuten op 170 graden.</p></div>""",
        "gone": [],
        "keep": ["Let op bij deze koekjes", "Haal ze uit de oven", "Knapperige speculaaskoekjes", "Kneed alles tot"],
        "unsure": False,
    },
    {
        "name": "faq-box-office",
        "lang": "en",
        "html": """<style>body{margin:0;font:16px/1.55 Arial}.w{max-width:760px;margin:auto;padding:20px}details{border:1px solid #ccc;margin:8px 0;padding:12px}summary{font-weight:bold}</style>
<div class="w"><p>Millpond Theatre</p><h1>Questions about booking online</h1><p>Most answers are here. For anything else, ring the box office between noon and six.</p><details open><summary>Can I swap my tickets?</summary><p>Yes, up to 48 hours before the show, for any other date in the same season.</p></details><details open id="cookies" class="cookies"><summary>Why do you ask me to accept cookies?</summary><p>We use cookies to hold your seats while you pay. If you reject them, the booking page cannot remember your choice of seats.</p><p><a href="#ch">Change your cookie settings</a></p></details><details open><summary>Is there parking nearby?</summary><p>The market square is free after 6 pm, two minutes on foot.</p></details></div>""",
        "gone": [],
        "keep": [
            "Why do you ask me to accept",
            "We use cookies to hold",
            "Change your cookie settings",
            "Is there parking nearby?",
        ],
        "unsure": False,
    },
    {
        "name": "sticky-toc-privacy",
        "lang": "en",
        "html": """<style>body{margin:0;font:16px/1.6 system-ui}.g{display:grid;grid-template-columns:240px 1fr;gap:30px;max-width:980px;margin:auto;padding:20px}.toc{position:sticky;top:12px;align-self:start;background:#f5f5f5;border:1px solid #ddd;padding:14px}.toc a{display:block;padding:3px 0}</style>
<div style="padding:14px 24px;border-bottom:1px solid #ccc"><b>Copse Housing Association</b></div>
<div class="g"><div class="toc" id="privacy-notice-nav"><b>Privacy notice</b><a href="#1">1. Who we are</a><a href="#2">2. What we collect</a><a href="#3">3. Cookies and consent</a><a href="#4">4. Your rights</a></div><div><h1>How we handle your information</h1><h2>Who runs this site</h2><p>We are a housing association with about four hundred homes. We keep the information we need to look after them.</p><h2>What we hold</h2><p>Your name, your address, your rent payments and the repairs you have reported.</p><h2>Small files on your device</h2><p>We set one cookie when you log in. We ask for consent before we set any others, and you can withdraw it whenever you like.</p><h2>What you may ask for</h2><p>You can ask for a copy of everything we hold about you.</p></div></div>""",
        "gone": [],
        "keep": ["3. Cookies and consent", "4. Your rights", "How we handle your information", "We ask for consent before"],
        "unsure": False,
    },
    {
        "name": "samtykke-klassetur",
        "lang": "no",
        "html": """<style>body{margin:0;font:16px/1.5 Calibri,Arial}.w{max-width:680px;margin:auto;padding:20px}.consent-form{border:2px solid #3a6ea5;padding:18px;border-radius:6px}label{display:block;margin:8px 0}</style>
<div class="w"><p>Fjellbekken skole – Foreldreportalen</p><h1>Klassetur til kystleden</h1><p>7. trinn reiser på tur i uke 23. Vi går mellom to hytter og overnatter én natt.</p><p>Turen er gratis, men elevene må ha med sovepose og mat til to dager.</p><div class="consent-form" id="consent"><h2>Samtykke fra foresatte</h2><p>Jeg samtykker til at barnet mitt deltar på turen, og at skolen kan dele nødvendige helseopplysninger med turlederne.</p><label><input type="checkbox"> Barnet mitt kan svømme</label><label><input type="checkbox"> Skolen kan ta bilder på turen</label><button>Jeg godtar</button> <button>Jeg godtar ikke</button></div><p>Fristen for å svare er 12. mai</p></div>""",
        "gone": [],
        "keep": [
            "Samtykke fra foresatte",
            "Jeg samtykker til at",
            "Jeg godtar ikke",
            "Fristen for å svare",
            "Klassetur til kystleden",
        ],
        "unsure": False,
    },
    {
        "name": "sleep-study-consent-dialog",
        "lang": "en",
        "html": """<style>body{margin:0;font:16px/1.5 Arial;background:#e8ecef}.p{padding:20px 30px}.back{position:fixed;inset:0;background:#0008;display:flex;align-items:center;justify-content:center}.consent-modal{background:#fff;width:560px;padding:24px;border-radius:6px}</style>
<div class="p"><b>Rowan Sleep Laboratory</b><h1>Night shift study</h1><p>We want to learn how people who work at night recover during their days off.</p><p>The study runs for three weeks and takes about ten minutes a day.</p></div>
<div class="back"><div class="consent-modal" role="dialog" aria-modal="true"><h2>Consent to take part</h2><p>Your answers are stored under a number, not under your name. We share the data with two partner universities for research only. You can stop at any time and ask us to delete your data.</p><label><input type="checkbox"> I have read the information sheet</label><br><label><input type="checkbox"> I agree to wear a wrist sensor</label><p><button>I consent</button> <button>I do not want to take part</button></p></div></div>""",
        "gone": [],
        "keep": ["Consent to take part", "Your answers are stored", "I agree to wear", "I do not want to take part"],
        "unsure": False,
    },
    {
        "name": "kertesz-hirlevel",
        "lang": "hu",
        "html": """<style>body{margin:0;font:16px/1.6 Arial}.o{padding:20px 32px;max-width:760px}.popup-overlay{position:fixed;inset:0;background:rgba(0,0,0,.55)}.popup{position:absolute;left:0;right:0;top:120px;margin:auto;width:440px;background:#fffdf4;padding:24px;text-align:center}</style>
<div class="o"><b>Zöld Kapu Kertészet</b><h1>Mit ültessünk ősszel?</h1><p>A gyümölcsfákat érdemes a lombhullás után elültetni, amikor a talaj még nem fagyott meg.</p><p>A gödröt a gyökérzet kétszeresére ássuk, és ültetés után alaposan öntözzük be.</p></div>
<div class="popup-overlay"><div class="popup" role="dialog"><h2>Iratkozzon fel hírlevelünkre!</h2><p>Havonta egyszer kertészeti tanácsokat és 10% kedvezményt küldünk az első rendeléséhez.</p><input placeholder="Az Ön címe"> <button>Feliratkozom</button><p><small>A feliratkozással elfogadja az adatkezelési tájékoztatót.</small></p><a href="#n">Köszönöm, nem kérem</a></div></div>""",
        "gone": [],
        "keep": ["Iratkozzon fel hírlevelünkre", "10% kedvezményt küldünk", "elfogadja az adatkezelési", "Mit ültessünk ősszel?"],
        "unsure": False,
    },
    {
        "name": "bag-evi-yas",
        "lang": "tr",
        "html": """<style>body{margin:0;font:17px/1.6 Georgia;background:#f8f3ee}.ic{padding:20px 40px}dialog{position:fixed;top:120px;border:0;padding:30px;width:420px;text-align:center;box-shadow:0 0 0 3000px rgba(40,0,10,.75)}</style>
<div class="ic"><b>Karataş Bağ Evi</b> &nbsp; Şaraplarımız &nbsp; Bağ turu<h1>Bağbozumu başladı</h1><p>Bu yıl üzümler eylülün ilk haftasında toplandı. Yaz serin geçtiği için asit dengesi çok iyi.</p><p>Hafta sonları bağ turumuza katılabilir, mahzende üç şarap tadabilirsiniz.</p></div>
<dialog open><h2>18 yaşından büyük müsünüz?</h2><p>Bu siteye girmek için yasal yaşta olmanız gerekir. Devam ederek kullanım koşullarını kabul etmiş olursunuz.</p><button>Evet, büyüğüm</button> <button>Hayır, çıkış</button></dialog>""",
        "gone": [],
        "keep": ["18 yaşından büyük müsünüz?", "yasal yaşta olmanız", "Hayır, çıkış", "Bağbozumu başladı"],
        "unsure": False,
    },
    {
        "name": "sapouni-apostoli",
        "lang": "el",
        "html": """<style>body{margin:0;font:16px/1.6 Arial}.p{padding:20px 32px 90px;max-width:760px}.notice-bar{position:fixed;bottom:0;left:0;right:0;background:#22506b;color:#fff;padding:14px 32px}.notice-bar button{margin-left:14px}</style>
<div class="p"><b>Σαπωνοποιείο Ελιά και Κύμα</b><h1>Σαπούνι από αγνό ελαιόλαδο</h1><p>Φτιάχνουμε το σαπούνι μας με την ψυχρή μέθοδο και το αφήνουμε να ωριμάσει για έξι εβδομάδες.</p><p>Είναι κατάλληλο για ευαίσθητα δέρματα και δεν περιέχει χρώματα ή συντηρητικά.</p><p>Πλάκα 120 γρ., 3,80 €</p></div>
<div class="notice-bar" role="alert">Λόγω των εορτών, οι παραγγελίες μετά τις 20 Δεκεμβρίου θα αποσταλούν τον Ιανουάριο. <a style="color:#fff" href="#a">Τρόποι αποστολής</a><button>Εντάξει</button></div>""",
        "gone": [],
        "keep": ["Λόγω των εορτών", "Τρόποι αποστολής", "Σαπούνι από αγνό ελαιόλαδο", "Πλάκα 120"],
        "unsure": False,
    },
    {
        "name": "reiestratsiia-hurtok",
        "lang": "uk",
        "html": """<style>body{margin:0;font:16px/1.5 Arial;background:#eef3f8}.k{background:#fff;max-width:520px;margin:40px auto;padding:28px;border-radius:8px}.k input[type=text],.k input[type=password]{display:block;width:100%;margin:8px 0;padding:8px;box-sizing:border-box}.terms{background:#f7f7f7;border:1px solid #ddd;padding:12px;font-size:14px}</style>
<div class="k"><p>Гурток юних астрономів «Сузір'я»</p><h1>Створіть обліковий запис</h1><p>Після реєстрації ви зможете записатися на спостереження та позичити телескоп на вихідні.</p><p>Заняття відбуваються щочетверга о шостій вечора.</p><input type="text" placeholder="Ім'я"><input type="password" placeholder="Пароль"><div class="terms"><label><input type="checkbox"> Я приймаю умови користування та політику конфіденційності, зокрема використання файлів cookie для входу</label></div><p><button>Зареєструватися</button></p><p>Вже маєте запис? <a href="#u">Увійти</a></p></div>""",
        "gone": [],
        "keep": ["Я приймаю умови користування", "Зареєструватися", "Створіть обліковий запис", "Вже маєте запис?"],
        "unsure": False,
    },
    {
        "name": "yinsi-shezhi",
        "lang": "zh",
        "html": """<style>body{margin:0;font:16px/1.7 'Noto Sans SC',sans-serif;background:#f5f6f8}.w{max-width:680px;margin:auto;padding:20px}.item{background:#fff;padding:14px 18px;margin:10px 0;border-radius:8px}</style>
<div class="w"><p>青竹读书 / 我的账户</p><h1>隐私设置</h1><p>您可以在这里决定我们如何使用您的阅读记录。更改会立即生效。</p><div class="item"><label><input type="checkbox" checked> 个性化推荐</label><p>根据您读过的书籍推荐新书。</p></div><div class="item"><label><input type="checkbox" checked disabled> 必要的 Cookie</label><p>用于保持登录状态，无法关闭。</p></div><div class="item"><label><input type="checkbox"> 统计分析 Cookie</label><p>帮助我们了解哪些功能最常用。</p></div><button>保存设置</button> <button>全部拒绝</button><p>如需注销账户，请前往账户安全页面。</p></div>""",
        "gone": [],
        "keep": ["隐私设置", "个性化推荐", "统计分析 Cookie", "全部拒绝", "如需注销账户"],
        "unsure": False,
    },
    {
        "name": "cookie-preferences-account",
        "lang": "en",
        "html": """<style>body{margin:0;font:16px/1.5 system-ui}.bar{background:#123;color:#fff;padding:14px 26px}.lay{display:flex}.side{width:190px;padding:20px;border-right:1px solid #ddd}.cookie-settings{padding:20px 30px;max-width:640px}fieldset{margin:12px 0;border:1px solid #bbb}</style>
<div class="bar"><b>Skein Transit</b> – travel cards and passes</div>
<div class="lay"><div class="side"><p>My cards</p><p>Journey history</p><p>Site preferences</p></div><form class="cookie-settings" id="cookie-settings"><h1>Cookie preferences</h1><p>Choose what we may store on this device. Your current choices are shown below.</p><p>Changes apply to this browser only, so repeat them on your phone if you use both.</p><fieldset><legend>Measurement cookies</legend><label><input type="radio" name="m"> On</label> <label><input type="radio" name="m" checked> Off</label></fieldset><fieldset><legend>Cookies that remember your stops</legend><label><input type="radio" name="s" checked> Allow</label> <label><input type="radio" name="s"> Do not allow</label></fieldset><button>Save changes</button></form></div>""",
        "gone": [],
        "keep": ["Cookie preferences", "Measurement cookies", "Save changes", "Journey history", "Skein Transit"],
        "unsure": False,
    },
    {
        "name": "sale-and-cookies-mixed",
        "lang": "en",
        "html": """<style>body{margin:0;font:16px/1.5 Arial}.h{padding:16px 30px;border-bottom:1px solid #ccc}.m{padding:16px 30px 140px;max-width:760px}.strip{position:fixed;bottom:0;left:0;right:0;background:#b3123f;color:#fff;padding:18px 30px}.strip a{color:#fff}</style>
<div class="h"><b>Cinder Cycling</b> &nbsp; Bikes &nbsp; Lights &nbsp; Clothing</div>
<div class="m"><h1>Lights for dark lanes</h1><p>A good front light is bright enough to see by and polite enough not to blind the car coming the other way.</p><p>All our lamps are tested on the same unlit road by the same two grumpy riders.</p><p>Beacon 400 front light, £45</p></div>
<div class="strip"><p>Our spring sale ends Sunday: 20% off all helmets with the code GREENHILL. We also use cookies to improve the shop, and by browsing on you accept them. <a href="#s">See sale items</a> · <a href="#c">About cookies</a> <button>OK, thanks</button></p></div>""",
        "gone": ["We also use cookies", "About cookies"],
        "keep": ["Our spring sale ends Sunday", "See sale items", "Lights for dark lanes", "Beacon 400"],
        "unsure": True,
    },
    {
        "name": "ryokan-in-flow",
        "lang": "ja",
        "html": """<style>body{margin:0;font:16px/1.9 'Noto Serif CJK JP',serif}.w{max-width:680px;margin:auto;padding:24px}</style>
<div class="w"><p>湯の宿 しおさい</p><h1>海を望む露天風呂</h1><p>当館の露天風呂は、朝五時から夜十一時までご利用いただけます。冬の朝は湯けむりの向こうに日の出が見えます。</p><p>このウェブサイトはクッキーを利用しています。設定はブラウザから変更できます。</p><p>夕食は地元の港で揚がった魚を中心に、季節の献立をご用意しております。食物アレルギーのある方は、ご予約の際にお知らせください。</p><p>駅からの送迎は無料です</p></div>""",
        "gone": ["このウェブサイトはクッキーを"],
        "keep": ["湯の宿 しおさい", "海を望む露天風呂", "夕食は地元の港で", "駅からの送迎"],
        "unsure": True,
    },
    {
        "name": "shadow-member-notice",
        "lang": "he",
        "html": """<div dir="rtl" style="font:17px/1.7 Arial"><div style="padding:16px 30px;background:#f0ead8"><b>מועדון השיט מפרץ השקט</b> &nbsp; לוח הפלגות &nbsp; קורסים</div><div style="padding:16px 30px;max-width:720px"><h1>עונת ההפלגות נפתחת</h1><p>ביום שישי הקרוב נצא להפלגה הראשונה של השנה. נפגשים ברציף בשעה שבע בבוקר.</p><p>מומלץ להביא כובע, מים ומעיל רוח דק. אפודי הצלה מחלקים במקום.</p></div>
<div><template shadowrootmode="open"><div dir="rtl" style="position:fixed;bottom:0;left:0;right:0;background:#1d3557;color:#fff;padding:18px 30px;font:16px/1.6 Arial"><div>חברי מועדון, חידוש החברות פתוח עד סוף החודש. האתר משתמש בעוגיות כדי לזהות אתכם בכניסה, והמשך הגלישה מהווה הסכמה לכך.</div><a style="color:#fff" href="#h">לחידוש החברות</a> <button>הבנתי</button></div></template></div></div>""",
        "gone": ["האתר משתמש בעוגיות"],
        "keep": ["חידוש החברות פתוח", "לחידוש החברות", "עונת ההפלגות נפתחת", "אפודי הצלה"],
        "unsure": True,
    },
    {
        "name": "grandma-tin-joke",
        "lang": "en",
        "html": """<style>body{margin:0;font:18px/1.6 Georgia;background:#fffaf5}.w{max-width:620px;margin:auto;padding:24px}.tin{position:fixed;right:18px;bottom:18px;width:260px;background:#fff;border:3px solid #d28b45;border-radius:14px;padding:14px;font-size:15px}</style>
<div class="w"><p>The Floury Apron</p><h1>Baking with my grandmother's tin</h1><p>The tin is dented and the lid no longer fits, but every batch of shortbread in this family has lived in it.</p><p>She wrote her recipes on the backs of envelopes. I have typed up the ones I could read.</p><p>Next week: treacle tart</p></div>
<div class="tin"><b>This site has cookies.</b><br>Some are in the tin, some are in your browser. Help yourself, or don't! <a href="#c">Which is which?</a> <button>Yum</button></div>""",
        "gone": ["This site has cookies.", "Some are in the tin", "Which is which?"],
        "keep": ["The Floury Apron", "Baking with my grandmother", "Next week: treacle tart"],
        "unsure": True,
    },
    {
        "name": "allotment-terms-bar",
        "lang": "en",
        "html": """<style>body{margin:0;font:16px/1.5 Arial}.w{padding:20px 30px 120px;max-width:760px}.b{position:fixed;bottom:0;left:0;right:0;background:#efe9d9;border-top:2px solid #7a6;padding:14px 30px}</style>
<div class="w"><b>Upper Meadow Allotments</b><h1>Plots and waiting list</h1><p>We have sixty-two plots, and three of them are half plots for people who are new to growing.</p><p>The water is turned off from November to March, so fill your butts before the clocks change.</p><p>Committee meets first Monday</p></div>
<div class="b">Using this site means you accept the site rules, the plot agreement, and that we keep a cookie to remember you. Gate code changes on 1 March: ask a neighbour. <a href="#r">Site rules</a> <button>I accept</button></div>""",
        "gone": ["we keep a cookie to remember"],
        "keep": ["Gate code changes on", "Upper Meadow Allotments", "Plots and waiting list", "Committee meets first Monday"],
        "unsure": True,
    },
]
