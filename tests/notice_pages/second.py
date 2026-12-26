"""Labelled drawn web pages with and without consent notices, second set."""

PAGES: list[dict] = [
    {
        "name": "clock-museum-wall",
        "lang": "en",
        "html": """<style>*{box-sizing:border-box}body{margin:0;font:18px/1.6 Palatino,serif;color:#2a2a2a}.strip{display:flex;gap:26px;padding:18px 48px;border-bottom:1px solid #b9a}.strip span:first-child{font-weight:bold;flex:1}.txt{padding:30px 48px;max-width:860px}#cmp-shell{position:fixed;inset:0;background:rgba(255,255,255,.55);backdrop-filter:blur(3px);z-index:2147483647;padding:60px 20px}#cmp-shell section{margin:auto;max-width:700px;background:#fff;border:1px solid #444;padding:30px;font:14px/1.55 Arial}#cmp-shell li{margin:4px 0}#cmp-shell button{width:32%;padding:12px 4px}</style>
<div class="strip"><span>Museum of Slow Clocks</span><span>Plan a visit</span><span>Collections</span><span>Become a friend</span></div>
<div class="txt"><h1>The hour that lasted a week</h1><p>In 1871 a clockmaker built a dial with a single hand that takes seven days to go round. It has stopped only twice.</p><p>See it wound by hand every Monday at ten, before the galleries fill up.</p><p>Galleries open until 5.30 pm</p></div>
<div id="cmp-shell"><section aria-labelledby="t"><h2 id="t">Before you continue</h2><p>With your permission, we and the organisations we work with place cookies on your device. Some are strictly necessary. Others tell us how you found us, or let us show you films hosted elsewhere. You can say yes to everything, say no to everything, or go through the list one by one. Your decision is kept for six months and can be changed from the link at the foot of every page.</p><ul><li>Audience measurement</li><li>Embedded video</li><li>Social sharing</li></ul><button>Reject all</button> <button>Manage options</button> <button>Accept all</button><p><a href="#pn">Read our privacy statement</a></p></section></div>""",
        "gone": ["Before you continue", "Audience measurement", "Manage options", "Read our privacy statement"],
        "keep": ["Museum of Slow Clocks", "Become a friend", "The hour that lasted", "Galleries open until"],
        "unsure": False,
    },
    {
        "name": "allotted-hours-chip",
        "lang": "en",
        "html": """<div style="max-width:600px;margin:40px 0 40px 90px;font:18px/1.65 Charter,Georgia,serif"><div style="color:#999">Allotted Hours</div><h1>On mending a zip</h1><p>I owned the jacket for eleven winters before the zip gave up, halfway up, on a railway platform.</p><p>It turns out that the slider is nearly always the culprit and that a pair of pliers will usually do.</p><div style="color:#999">Filed under: repairs</div></div>
<div style="position:fixed;left:14px;bottom:14px;background:#ffe9a8;border-radius:20px;padding:8px 16px;font:13px sans-serif">Cookies help us count readers. <a href="#y">OK</a></div>""",
        "gone": ["Cookies help us count readers"],
        "keep": ["Allotted Hours", "On mending a zip", "Filed under: repairs"],
        "unsure": False,
    },
    {
        "name": "parish-plain-last-line",
        "lang": "en",
        "html": """<style>body{margin:0;font:16px/1.5 Tahoma}#top{background:#5a2a4d;color:#fff;padding:12px 20px}#menu{background:#eee;padding:8px 20px}#mid{padding:16px 20px}td{padding:4px 18px 4px 0}</style>
<div id="top"><h2>Nether Wold Town Council</h2></div><div id="menu">Home | Councillors | Minutes | Hall hire</div>
<div id="mid"><h1>Resurfacing of Church Lane</h1><p>Contractors will close the lane between the war memorial and the ford from Monday to Wednesday. Residents will be let through on foot.</p><p>Bins should be left at the corner by seven in the morning on collection day.</p><table><tr><td>Clerk's office</td><td>Tuesday and Thursday mornings</td></tr><tr><td>Hall bookings</td><td>Ask at the post office</td></tr></table></div>
<div style="background:#ddd;padding:10px 20px"><p>The council's website places cookies on your computer to help us make it better. To find out more, see our <a href="#pc">privacy and cookies page</a>. <input type="button" value="Hide this message"></p></div>""",
        "gone": ["website places cookies on your computer", "privacy and cookies page"],
        "keep": ["Nether Wold Town Council", "Hall hire", "Ask at the post office", "Resurfacing of Church Lane"],
        "unsure": False,
    },
    {
        "name": "lamp-shop-toggle-dialog",
        "lang": "en",
        "html": """<style>body{margin:0;font:15px/1.5 Futura,sans-serif;background:#f3f1ee}.nav{padding:20px;text-align:center;letter-spacing:1px}.shelf{display:flex;flex-wrap:wrap;gap:14px;padding:0 40px}.shelf figure{margin:0;background:#fff;width:220px;padding:14px}.intro{padding:0 40px}dialog::backdrop{background:#0009}dialog.sheet{position:fixed;inset:auto 0 0 auto;margin:0;height:100vh;width:380px;border:0;box-sizing:border-box;padding:28px;box-shadow:-10px 0 40px #0005}.line{display:flex;justify-content:space-between;border-bottom:1px solid #ddd;padding:10px 0}</style>
<div class="nav">Wick &amp; Glow — Table lamps — Floor lamps — Bulbs — Bag (4)</div>
<div class="intro"><h1>Light for long evenings</h1><p>We turn our lamp bases from storm-felled ash and wire them by hand in a former bakery.</p><p>Shades can be ordered in any of nine linens.</p></div>
<div class="shelf"><figure>Heron table lamp<br>$180</figure><figure>Owl reading lamp<br>$145</figure><figure>Spare shade, oat linen<br>$38</figure></div>
<dialog open class="sheet"><a href="#shut" style="float:right">✕</a><h3>Cookie preferences centre</h3><p>When you visit any website, it may store or retrieve information on your browser, mostly in the form of cookies. This information might be about you, your preferences or your device. Blocking some types of cookies may impact your experience of the site.</p><div class="line"><span>Strictly necessary</span><span>Always active</span></div><div class="line"><label for="pf">Performance</label><input id="pf" type="checkbox"></div><div class="line"><label for="tg">Targeting</label><input id="tg" type="checkbox"></div><p><button>Confirm my choices</button></p></dialog>""",
        "gone": ["Cookie preferences centre", "Always active", "Targeting", "Confirm my choices"],
        "keep": ["Light for long evenings", "Heron table lamp", "Spare shade, oat linen", "any of nine linens"],
        "unsure": False,
    },
    {
        "name": "heideblatt-zustimmung",
        "lang": "de",
        "html": """<style>body{margin:0;font:17px/1.5 Georgia,serif}.k{padding:10px 24px;border-bottom:2px solid #004a7c}.k span{font-size:32px;font-weight:bold;color:#004a7c}.s{max-width:720px;padding:10px 24px}.x1{position:fixed;inset:0;background:#000c}.x2{position:relative;width:640px;margin:7vh auto;background:#fff;padding:26px 30px;font:14px/1.5 Arial}.x2 button{display:block;width:100%;padding:12px;margin:8px 0}</style>
<div class="k"><span>Heideblatt</span> Region · Sport · Wetter · E-Paper</div>
<div class="s"><h1>Wolf streift durch Kiefernwald bei Moorwinkel</h1><p>Eine Wildkamera hat in der Nacht zum Dienstag ein einzelnes Tier aufgenommen. Das Forstamt geht von einem durchziehenden Jungwolf aus.</p><p>Schäfer der Umgebung wurden informiert und können Zäune ausleihen.</p></div>
<div class="x1"><div class="x2"><h2>Mit Werbung und Tracking weiterlesen</h2><p>Wir und unsere 163 Partner verarbeiten personenbezogene Daten, etwa Ihre IP-Adresse, mithilfe von Technologien wie Cookies, um Informationen auf Ihrem Gerät zu speichern und darauf zuzugreifen. So können wir personalisierte Anzeigen ausspielen, Inhalte messen und unsere Produkte weiterentwickeln. Einige Partner fragen nicht nach Ihrer Einwilligung, sondern berufen sich auf ihr berechtigtes Interesse. Ihre Zustimmung können Sie jederzeit über den Link „Privatsphäre“ am Seitenende widerrufen.</p><button>Zustimmen und weiter</button><button>Ablehnen</button><a href="#e">Zwecke und Partner anzeigen</a></div></div>""",
        "gone": [
            "Mit Werbung und Tracking weiterlesen",
            "Wir und unsere 163 Partner",
            "Zustimmen und weiter",
            "Zwecke und Partner anzeigen",
        ],
        "keep": ["Heideblatt", "Wolf streift durch", "Schäfer der Umgebung"],
        "unsure": False,
    },
    {
        "name": "laine-sans-accepter",
        "lang": "fr",
        "html": """<style>body{margin:0;font:16px/1.5 Avenir,sans-serif}.a{padding:14px 34px;display:flex;gap:20px}.a b{flex:1}.b{padding:0 34px;max-width:780px}aside{position:fixed;right:0;bottom:30px;width:330px;background:#fef6fa;border:1px solid #c58;border-right:0;padding:18px;font-size:14px}aside div a{display:inline-block;border:1px solid #a36;color:#a36;padding:7px 12px;text-decoration:none;margin:4px 4px 0 0}</style>
<div class="a"><b>La Pelote Bleue</b><span>Laines</span><span>Aiguilles</span><span>Patrons</span><span>Panier : 27,00 €</span></div>
<div class="b"><h1>Mérinos filé en montagne</h1><p>Une laine ronde et élastique, douce à même la peau, teinte en petits bains de six écheveaux.</p><p>Pour un pull taille M, comptez cinq pelotes et un peu de patience.</p><p>Écheveau de 100 g : 13,50 €</p></div>
<aside><a href="#csa" style="float:right;font-size:12px">Continuer sans accepter</a><p style="clear:both"><strong>Un petit cookie avec votre tricot ?</strong></p><p>Nous et nos prestataires déposons des traceurs pour mesurer la fréquentation de la boutique et vous proposer des publicités adaptées à vos centres d'intérêt. Votre choix est conservé pendant six mois.</p><div><a href="#par">Paramétrer</a><a href="#oui">J'accepte</a></div></aside>""",
        "gone": ["Continuer sans accepter", "Un petit cookie avec", "déposons des traceurs", "Paramétrer"],
        "keep": ["La Pelote Bleue", "Panier : 27,00 €", "Mérinos filé en montagne", "Écheveau de 100 g"],
        "unsure": False,
    },
    {
        "name": "panaderia-aviso-flotante",
        "lang": "es",
        "html": """<style>body{margin:0;background:#fffdf8;font:17px/1.5 Optima,sans-serif}h1{color:#8a4b08}.zona{max-width:720px;margin:auto;padding:24px}ul.pan{columns:2}.pie-flotante{position:fixed;z-index:20;bottom:0;width:100%;background:#3b2a1a;color:#fff;text-align:center;padding:10px 0;font-size:14px}.pie-flotante a{color:#fc9}</style>
<div class="zona"><h1>Panadería El Horno Viejo</h1><p>Amasamos de noche y horneamos con leña de encina. La masa madre tiene más años que nuestro aprendiz.</p><h2>Hoy en el mostrador</h2><ul class="pan"><li>Hogaza de centeno</li><li>Pan de aceite</li><li>Galletas de anís</li><li>Empanada de bonito</li></ul><p>Si quiere reservar una tarta, pásese por la tienda antes del jueves.</p><p>Cerramos los domingos por la tarde</p></div>
<div class="pie-flotante">Esta web usa cookies para funcionar correctamente. <a href="#a">Vale</a> | <a href="#r">Rechazar</a> | <a href="#l">Leer la política</a></div>""",
        "gone": ["Esta web usa cookies", "Rechazar", "Leer la política"],
        "keep": ["Panadería El Horno Viejo", "Galletas de anís", "Cerramos los domingos"],
        "unsure": False,
    },
    {
        "name": "gazzetta-colle-continua",
        "lang": "it",
        "html": """<style>body{margin:0;font:17px/1.5 Georgia}.su{position:sticky;top:0;background:#f8f8f8;border-bottom:3px solid #b00;padding:16px 30px;font:13px/1.5 Arial;z-index:5}.su .chiudi{float:right;color:#b00;font-weight:bold}.testata{font-size:36px;padding:14px 30px;border-bottom:1px solid #000}.corpo{display:grid;grid-template-columns:2fr 1fr;gap:30px;padding:10px 30px}</style>
<div class="su"><a class="chiudi" href="#c">Continua senza accettare</a><p>Noi e terze parti selezionate utilizziamo cookie o tecnologie simili per finalità tecniche e, con il tuo consenso, anche per altre finalità come specificato nella <u>cookie policy</u>. Il rifiuto del consenso può rendere non disponibili le relative funzioni. Usa il pulsante “Accetta” per acconsentire.</p><button>Scopri di più e personalizza</button> <button>Accetta</button></div>
<div class="testata">La Gazzetta del Colle</div>
<div class="corpo"><div><h1>Riapre il sentiero delle fontane</h1><p>Dopo la frana di novembre, i volontari hanno sistemato i gradini e ripulito le tre sorgenti lungo il percorso.</p><p>L'inaugurazione è prevista per sabato mattina, con partenza dalla piazza del municipio.</p></div><div><h3>I più letti</h3><p>Sagra della castagna, il programma completo</p></div></div>""",
        "gone": ["Continua senza accettare", "Noi e terze parti selezionate", "Scopri di più e personalizza"],
        "keep": ["La Gazzetta del Colle", "Riapre il sentiero", "I più letti", "Sagra della castagna"],
        "unsure": False,
    },
    {
        "name": "istituto-barra-iniziale",
        "lang": "it",
        "html": """<div id="cookieChoiceInfo" style="background:#e4e4e4;text-align:center;padding:9px;font:14px Arial"><span>I cookie ci aiutano a fornire i nostri servizi. Utilizzando tali servizi, accetti l'utilizzo dei cookie da parte nostra.</span> <a href="#i">Informazioni</a> <a href="#o">OK</a></div>
<div style="background:#004d99;color:#fff;padding:18px 24px;font:bold 22px Arial">Istituto Comprensivo Colle Sereno</div>
<div style="font:16px/1.5 Arial;padding:16px 24px;max-width:780px"><p>Didattica | Segreteria | Albo online</p><h1>Circolare n. 48: colloqui con le famiglie</h1><p>I colloqui del primo quadrimestre si terranno il 4 e il 5 dicembre, dalle 15 alle 18, nelle aule del piano terra.</p><p>I genitori prenotano il proprio turno attraverso il diario dell'alunno. Si raccomanda la puntualità.</p><p>Il dirigente scolastico</p></div>""",
        "gone": ["I cookie ci aiutano", "accetti l'utilizzo dei cookie", "Informazioni"],
        "keep": ["Istituto Comprensivo Colle Sereno", "Albo online", "Circolare n. 48", "Il dirigente scolastico"],
        "unsure": False,
    },
    {
        "name": "camara-rodape-colante",
        "lang": "pt",
        "html": """<style>body{margin:0;font:16px/1.55 Roboto,Arial}.faixa{background:#006847;color:#fff;padding:16px 28px}.c{padding:16px 28px;max-width:800px}.lgpd{position:sticky;bottom:0;background:#fff;border-top:1px solid #999;padding:14px 28px;display:flex;gap:20px;align-items:center;font-size:14px}</style>
<div class="faixa"><b>Prefeitura de Serra Mansa</b> &nbsp; Serviços &nbsp; Transparência &nbsp; Ouvidoria</div>
<div class="c"><h1>Vacinação contra a gripe começa na segunda</h1><p>As doses estarão disponíveis em todos os postos de saúde do município, das 8h às 17h, sem necessidade de agendamento.</p><p>Leve documento com foto e a caderneta de vacinação. Idosos com dificuldade de locomoção podem pedir atendimento em casa.</p><p>Telefone do posto central: ramal 22</p></div>
<div class="lgpd"><span>Este portal usa cookies e outras tecnologias semelhantes para melhorar a sua experiência, de acordo com a nossa Política de Privacidade e, ao continuar navegando, você concorda com estas condições.</span><button>Prosseguir</button></div>""",
        "gone": ["Este portal usa cookies", "Prosseguir"],
        "keep": ["Prefeitura de Serra Mansa", "Ouvidoria", "Vacinação contra a gripe", "Telefone do posto central"],
        "unsure": False,
    },
    {
        "name": "azulejo-loja-modal",
        "lang": "pt",
        "html": """<style>body{margin:0;font:16px/1.5 Lato,Arial}.t{display:flex;justify-content:space-between;padding:18px 36px;border-bottom:2px solid #1d4e89}.c{padding:10px 36px}.p{display:grid;grid-template-columns:repeat(3,1fr);gap:12px;padding:0 36px}.p div{border:1px solid #cde;padding:12px}</style>
<div class="t"><b>Oficina Azul e Branco</b><span>Azulejos · Painéis · Contactos · Carrinho</span></div>
<div class="c"><h1>Azulejos pintados um a um</h1><p>Trabalhamos com barro vermelho e vidrado branco, como se fazia na oficina do nosso bisavô.</p><p>Aceitamos encomendas de painéis com desenho próprio, com um prazo de cinco semanas.</p></div>
<div class="p"><div>Andorinha, 14 x 14 cm</div><div>Barco rabelo, 14 x 14 cm</div><div>Número de porta, 9,50 €</div></div>
<div style="position:fixed;top:0;right:0;bottom:0;left:0;background:rgba(29,78,137,.6)"><div role="dialog" aria-modal="true" style="background:#fff;width:500px;margin:90px auto;padding:28px;border-top:8px solid #1d4e89"><h2>Definições de cookies</h2><p>Usamos cookies próprios e de terceiros. Os cookies estritamente necessários estão sempre ligados. Para os restantes, precisamos da sua autorização, que pode retirar quando quiser.</p><p><label><input type="checkbox"> Cookies de desempenho</label></p><p><label><input type="checkbox"> Cookies de publicidade</label></p><input type="button" value="Guardar"> <a href="#t">Permitir todos</a></div></div>""",
        "gone": ["Definições de cookies", "Cookies de desempenho", "Cookies de publicidade", "Permitir todos"],
        "keep": ["Oficina Azul e Branco", "Azulejos pintados um a um", "Andorinha, 14 x 14 cm", "Número de porta"],
        "unsure": False,
    },
    {
        "name": "docs-no-skyggerot",
        "lang": "no",
        "html": """<style>body{margin:0;font:15px/1.6 Inter,Arial;display:grid;grid-template-columns:230px 1fr;min-height:100vh}.v{background:#18222d;color:#cde;padding:22px}.h{padding:22px 40px;max-width:680px}code{background:#eee;padding:1px 5px}</style>
<div class="v"><b>Lomvi utviklerdokumentasjon</b><p>Kom i gang</p><p>Autentisering</p><p>Feilkoder</p></div>
<div class="h"><h1>Autentisering med nøkler</h1><p>Hver forespørsel må ha en nøkkel i toppfeltet <code>X-Lomvi-Key</code>. Du lager nøkkelen på prosjektsiden.</p><p>En nøkkel varer i 90 dager. Etter det svarer tjenesten med feilkode 401 til du har laget en ny.</p><p>Neste: Feilkoder og hva de betyr</p></div>
<lomvi-consent><template shadowrootmode="open"><style>:host{all:initial}.kort{position:fixed;right:24px;bottom:24px;width:320px;background:#18222d;color:#fff;font:14px/1.5 Arial;padding:18px;border-radius:8px}.kort a{color:#9cf}</style><div class="kort"><p>Vi bruker informasjonskapsler til statistikk og for å huske innstillingene dine. Du velger selv om du vil si ja.</p><button>Godta alle</button> <button>Avvis</button><p><a href="#t">Tilpass valgene</a></p></div></template></lomvi-consent>""",
        "gone": ["Vi bruker informasjonskapsler", "Godta alle", "Avvis", "Tilpass valgene"],
        "keep": ["Lomvi utviklerdokumentasjon", "Autentisering med nøkler", "varer i 90 dager", "Neste: Feilkoder"],
        "unsure": False,
    },
    {
        "name": "saaristo-lehti-modaali",
        "lang": "fi",
        "html": """<style>body{margin:0;font:17px/1.55 Merriweather,Georgia,serif}.otsake{background:#12355b;color:#fff;padding:14px 26px;font-size:26px}.juttu{max-width:700px;padding:14px 26px}.sp_veil{position:fixed;inset:0;background:#0007}.sp_container{position:fixed;left:0;right:0;bottom:0;max-height:80vh;background:#fff;padding:26px 12%;font:14px/1.55 Arial;box-sizing:border-box}.sp_container button{padding:11px 22px;margin-right:10px}</style>
<div class="otsake">Saariston Sanomat</div>
<div class="juttu"><h1>Yhteysalus jää telakalle kesäkuuhun</h1><p>Korvaava alus liikennöi kahdesti päivässä, mutta autoja siihen mahtuu vain kuusi. Varaukset tehdään puhelimitse.</p><p>Saaren kauppias on tilannut varastoon ylimääräiset jauhot ja kahvit.</p><p>Merisää: etelätuulta 7 m/s</p></div>
<div class="sp_veil"></div><div class="sp_container"><h2>Tietojesi käyttö ja evästeet</h2><p>Me ja huolella valitut kumppanimme käytämme evästeitä ja tallennamme laitteellesi tietoja, jotta voimme tarjota sinulle toimivan palvelun, kohdentaa mainontaa ja mitata sen tehoa. Osa tiedoista voidaan siirtää EU:n ulkopuolelle. Voit muuttaa valintojasi milloin tahansa sivun alalaidan linkistä.</p><button>Hyväksy kaikki</button><button>Hylkää kaikki</button><button>Asetukset</button></div>""",
        "gone": ["Tietojesi käyttö ja evästeet", "huolella valitut kumppanimme", "Hylkää kaikki", "Asetukset"],
        "keep": ["Saariston Sanomat", "Yhteysalus jää telakalle", "Saaren kauppias", "Merisää"],
        "unsure": False,
    },
    {
        "name": "blog-grzyby-zagniezdzony",
        "lang": "pl",
        "html": """<div><div style="font:17px/1.6 Georgia;max-width:680px;margin:auto;padding:20px"><h3>Leśne Zapiski</h3><h1>Pierwsze rydze tej jesieni</h1><p>Wyszliśmy o świcie, jeszcze we mgle. Pod młodymi sosnami, tam gdzie zawsze, czekała cała rodzina rydzów.</p><p>Najlepsze są smażone na maśle, z odrobiną soli. Nic więcej im nie trzeba.</p><p>Archiwum wpisów: wrzesień, sierpień</p></div>
<div><div><div><div style="position:fixed;top:20px;right:20px;width:300px"><div style="background:#26332b;padding:2px"><div style="background:#fff;padding:16px;font:14px/1.5 Arial"><div><span>Ciasteczka na blogu</span> <a href="#zam" title="x" style="float:right;text-decoration:none">✖</a></div><div><p>Blog zapisuje na Twoim urządzeniu ciasteczka, dzięki którym wiem, które wpisy czytacie najchętniej. Dalsze przeglądanie oznacza zgodę na ich użycie.</p></div><div><a href="#sz">Szczegóły</a> <a href="#zg">Zgadzam się</a></div></div></div></div></div></div></div></div>""",
        "gone": ["Ciasteczka na blogu", "Blog zapisuje na Twoim", "Szczegóły", "Zgadzam się"],
        "keep": ["Leśne Zapiski", "Pierwsze rydze tej jesieni", "Archiwum wpisów"],
        "unsure": False,
    },
    {
        "name": "vasutmuzeum-felso-sav",
        "lang": "hu",
        "html": """<style>body{margin:0;padding-top:90px;font:16px/1.6 'PT Sans',Arial}.suti{position:fixed;top:0;left:0;right:0;background:#7a1f1f;color:#fff;padding:14px 30px;font-size:14px}.suti a{color:#fd9}.t{padding:0 30px;max-width:800px}</style>
<div class="t"><b>Kisvasút Múzeum</b> &nbsp; Menetrend &nbsp; Jegyek &nbsp; Kiállítás<h1>Gőzös a hegyoldalban</h1><p>Hétvégente a százéves mozdony húzza a nyitott kocsikat a völgyből a kilátóig. Az út negyven percig tart.</p><p>A fűtőházban a gyerekek kipróbálhatják a sípot és a váltóállító kart.</p><p>Felnőtt jegy 2 400 Ft</p></div>
<div class="suti">Honlapunk sütiket használ a jobb felhasználói élmény érdekében. A böngészés folytatásával Ön elfogadja a sütik használatát. <a href="#ta">Adatkezelési tájékoztató</a> <button>Elfogadom</button> <button>Elutasítom</button></div>""",
        "gone": ["Honlapunk sütiket használ", "Adatkezelési tájékoztató", "Elutasítom"],
        "keep": ["Kisvasút Múzeum", "Gőzös a hegyoldalban", "Felnőtt jegy", "a váltóállító kart"],
        "unsure": False,
    },
    {
        "name": "kilim-magaza-kategori",
        "lang": "tr",
        "html": """<style>body{margin:0;font:15px/1.6 Verdana}.u{padding:16px 28px;border-bottom:1px solid #ccc}.i{padding:0 28px;max-width:760px}.kvk{position:fixed;left:20px;bottom:20px;width:380px;background:#fff;box-shadow:0 2px 30px #0006;padding:20px;font-size:13px}.kvk ul{list-style:none;padding:0}.kvk li{padding:5px 0;border-bottom:1px solid #eee}</style>
<div class="u"><b>Dokuz Düğüm Kilim</b> &nbsp; Yeni gelenler &nbsp; Yastıklar &nbsp; Sepetim (1)</div>
<div class="i"><h1>Kök boyalı yün kilimler</h1><p>İplikler ceviz kabuğu, kökboya ve çivit otuyla boyanır. Bu yüzden her kilimin rengi biraz farklıdır.</p><p>Kilimleri düz bir zeminde, gölgede kurutmanızı öneririz.</p><p>Türkiye içi kargo ücretsizdir</p></div>
<div class="kvk"><b>Çerez tercihlerinizi yönetin</b><p>Sitemizin çalışması için zorunlu çerezler kullanıyoruz. İzin verirseniz performans ve reklam çerezlerinden de yararlanırız. Ayrıntılar için Aydınlatma Metni'ni inceleyebilirsiniz.</p><ul><li><input type="checkbox" checked disabled> Zorunlu</li><li><input type="checkbox"> Performans</li><li><input type="checkbox"> Reklam ve hedefleme</li></ul><button>Tümünü kabul et</button> <button>Seçimimi kaydet</button></div>""",
        "gone": ["Çerez tercihlerinizi yönetin", "Reklam ve hedefleme", "Tümünü kabul et", "Seçimimi kaydet"],
        "keep": ["Dokuz Düğüm Kilim", "Sepetim (1)", "Kök boyalı yün kilimler", "kargo ücretsizdir"],
        "unsure": False,
    },
    {
        "name": "zastosunok-kroky",
        "lang": "uk",
        "html": """<style>body{margin:0;font:17px/1.6 Montserrat,Arial;text-align:center}.v{background:#fdf0d5;padding:50px 20px}.v button{background:#e07a1f;color:#fff;border:0;padding:12px 28px;border-radius:8px}.z{max-width:640px;margin:20px auto}</style>
<div class="v"><h2>Тихий Крок</h2><h1>Прогулянки без поспіху</h1><p>Застосунок підкаже маршрут на пів години, годину або цілий день.</p><button>Спробувати безкоштовно</button></div>
<div class="z"><p>Ми збираємо стежки, які перевірили місцеві жителі: де є лавка, де джерело, а де злий пес.</p><p>Жодних рейтингів і змагань. Просто йдіть.</p></div>
<div style="position:fixed;bottom:0;left:0;right:0;background:#222;color:#fff;padding:16px;font-size:14px;text-align:left">Ми використовуємо файли cookie, щоб аналізувати відвідуваність і покращувати сайт. Натискаючи «Прийняти», ви погоджуєтеся з їх використанням. <a href="#n" style="color:#fc6">Налаштувати</a> <button>Відхилити</button></div>""",
        "gone": ["Ми використовуємо файли cookie", "Налаштувати", "Відхилити"],
        "keep": ["Тихий Крок", "Прогулянки без поспіху", "Спробувати безкоштовно", "Просто йдіть"],
        "unsure": False,
    },
    {
        "name": "shanjian-boke",
        "lang": "zh",
        "html": """<div style="max-width:640px;margin:0 auto;padding:24px;font:17px/1.9 'Noto Serif SC',serif"><p style="color:#888">山间手记</p><h1>一壶春茶</h1><p>清明前后，山上的雾还没有散，邻居已经背着竹篓下来了。她说今年雨水少，茶叶长得慢，香气却更足。</p><p>我用井水泡了一壶，第一泡太急，有些苦；第二泡才慢慢甜起来。</p><p>上一篇：修补旧竹椅</p></div>
<div style="position:fixed;bottom:16px;left:50%;transform:translateX(-50%);background:#fff;border:1px solid #aaa;border-radius:6px;padding:12px 20px;font:14px/1.6 sans-serif;white-space:nowrap">本网站使用 Cookie 来改善您的浏览体验。<a href="#z">了解详情</a> <button>接受</button> <button>拒绝</button></div>""",
        "gone": ["本网站使用 Cookie", "了解详情", "拒绝"],
        "keep": ["山间手记", "一壶春茶", "上一篇：修补旧竹椅"],
        "unsure": False,
    },
    {
        "name": "moatza-ugiyot",
        "lang": "he",
        "html": """<style>.r{direction:rtl;font:16px/1.7 Arial}.r .e{background:#0b5563;color:#fff;padding:16px 28px}.r .g{padding:16px 28px;max-width:780px}.r .h{position:fixed;bottom:0;right:0;left:0;background:#f7f7f7;border-top:3px solid #0b5563;padding:14px 28px;font-size:14px}</style>
<div class="r"><div class="e"><b>המועצה המקומית גבעת הזית</b> &nbsp; תשלומים &nbsp; חינוך &nbsp; מוקד</div><div class="g"><h1>שינויים בפינוי האשפה</h1><p>החל מהשבוע הבא יפונו הפחים בשכונה הצפונית בימי שני וחמישי. נא להוציא את הפחים עד השעה שש בבוקר.</p><p>גזם יש להניח ליד הבית רק בערב שלפני יום האיסוף.</p><p>קבלת קהל בימי שלישי</p></div>
<div class="h">אתר זה עושה שימוש בקובצי Cookie לצורך תפעול האתר ושיפור חוויית הגלישה. המשך השימוש באתר מהווה הסכמה למדיניות הפרטיות שלנו. <a href="#m">למידע נוסף</a> <button>אישור</button></div></div>""",
        "gone": ["אתר זה עושה שימוש", "למידע נוסף", "אישור"],
        "keep": ["המועצה המקומית גבעת הזית", "שינויים בפינוי האשפה", "קבלת קהל בימי שלישי"],
        "unsure": False,
    },
    {
        "name": "footer-column-notice",
        "lang": "en",
        "html": """<style>body{margin:0;font:16px/1.6 'Source Sans Pro',Arial}.docs{max-width:760px;margin:auto;padding:24px}footer{border-top:1px solid #bbb;background:#fafafa;padding:20px 40px;display:grid;grid-template-columns:1fr 2fr 1fr;gap:28px;font-size:14px}pre{background:#272822;color:#eee;padding:12px}</style>
<div class="docs"><p>Gannet / Command reference</p><h1>gannet sync</h1><p>Copies changed files from one folder to another and prints a line for each of them.</p><pre>gannet sync ./notes /mnt/backup --dry-run</pre><p>With the dry run option nothing is written, so it is a safe way to see what would happen.</p></div>
<footer><div><b>Project</b><br><a href="#a">Changelog</a><br><a href="#b">Report a bug</a></div><section><p>These docs set two cookies: one for your colour theme and one for anonymous statistics. Are you happy with that?</p><a href="#1">Allow both</a> / <a href="#2">Theme only</a> / <a href="#3">Neither</a></section><div>Text under a free licence.<br>Built on a rainy Thursday.</div></footer>""",
        "gone": ["These docs set two cookies", "Allow both", "Theme only", "Neither"],
        "keep": ["Report a bug", "Text under a free licence", "Built on a rainy Thursday", "gannet sync ./notes"],
        "unsure": False,
    },
    {
        "name": "kopfzeile-apotheke-ck",
        "lang": "de",
        "html": """<style>body{margin:0;font:16px/1.5 Arial}header{background:#f4faf4;border-bottom:1px solid #9c9;padding:14px 30px}header .o{display:flex;justify-content:space-between}header nav a{margin-right:20px}header p.klein{background:#fff;border:1px solid #cdc;padding:8px 12px;font-size:13px}.i{padding:10px 30px;max-width:780px}</style>
<header><div class="o"><b>Gärtnerei Wiesengrund</b><span>Merkzettel (5) · Mein Konto</span></div><p class="klein">Unser Online-Shop setzt Cookies ein, um Merkzettel und Warenkorb zu speichern und Zugriffe auszuwerten. <a href="#ab">Auswertung ablehnen</a> · <a href="#ei">Einverstanden</a> · <a href="#da">Datenschutzerklärung</a></p><nav><a href="#s">Stauden</a><a href="#r">Rosen</a><a href="#g">Gehölze</a><a href="#z">Zubehör</a></nav></header>
<div class="i"><h1>Pflanzzeit für Rosen</h1><p>Wurzelnackte Rosen kommen von Oktober bis Dezember in die Erde. Stellen Sie die Pflanzen vorher einige Stunden ins Wasser.</p><p>Die Veredelungsstelle sollte fünf Zentimeter unter der Erde liegen, damit sie im Winter geschützt ist.</p><p>Beetrose „Abendrot“, 13,90 €</p></div>""",
        "gone": ["Unser Online-Shop setzt Cookies", "Auswertung ablehnen", "Einverstanden", "Datenschutzerklärung"],
        "keep": ["Gärtnerei Wiesengrund", "Merkzettel (5)", "Stauden", "Zubehör", "Pflanzzeit für Rosen"],
        "unsure": False,
    },
    {
        "name": "pinakothiki-plai",
        "lang": "el",
        "html": """<style>body{margin:0;font:16px/1.6 Arial}.ol{display:flex;gap:26px;padding:20px 30px}.ol main{flex:2}.ol aside{flex:1;background:#f2f2f2;padding:4px 16px}.ol aside div{border-bottom:1px solid #ccc;padding:10px 0;font-size:14px}</style>
<div style="padding:16px 30px;border-bottom:3px solid #345"><b>Δημοτική Πινακοθήκη Ασπρόβραχου</b></div>
<div class="ol"><main><h1>Θάλασσα σε χαρτί</h1><p>Η έκθεση παρουσιάζει εβδομήντα υδατογραφίες από το αρχείο της πόλης, πολλές από αυτές για πρώτη φορά.</p><p>Την Κυριακή η επιμελήτρια ξεναγεί το κοινό στις αίθουσες του ισογείου.</p></main><aside><div><b>Ώρες λειτουργίας</b><br>Τρίτη έως Κυριακή, 10:00–18:00</div><div>Χρησιμοποιούμε cookies για να σας προσφέρουμε καλύτερη εμπειρία περιήγησης. <a href="#o">Όροι χρήσης cookies</a><br><button>Αποδοχή</button> <button>Απόρριψη</button></div><div><b>Επόμενη εκδήλωση</b><br>Εργαστήρι για παιδιά, 14 Μαΐου</div></aside></div>""",
        "gone": ["Χρησιμοποιούμε cookies", "Όροι χρήσης cookies", "Απόρριψη"],
        "keep": ["Ώρες λειτουργίας", "Επόμενη εκδήλωση", "Εργαστήρι για παιδιά", "Θάλασσα σε χαρτί"],
        "unsure": False,
    },
    {
        "name": "gakuen-dock-ue-e",
        "lang": "ja",
        "html": """<style>body{margin:0;font:15px/1.8 Meiryo,sans-serif}.a{background:#1c4587;color:#fff;padding:14px 28px}.n{padding:14px 28px 170px;max-width:760px}.kotei{position:fixed;bottom:0;left:0;right:0}.kotei p{margin:0}.kotei .link{display:flex;background:#1c4587}.kotei .link a{flex:1;color:#fff;text-align:center;padding:12px;text-decoration:none}.kotei .shirase{background:#fffbe6;border-top:1px solid #cc9;padding:10px 28px;font-size:13px}</style>
<div class="a"><b>若葉台小学校</b></div>
<div class="n"><h1>運動会のお知らせ</h1><p>今年の運動会は十月十二日の土曜日に行います。雨の場合は翌日に延期し、当日の朝六時にこのページでご案内します。</p><p>お弁当と水筒、帽子を忘れずにご用意ください。校庭にはテントを四張り設置します。</p><p>校長室だより 第七号</p></div>
<div class="kotei"><div class="shirase"><p>本サイトは、閲覧状況を把握するためにCookieを利用しております。Cookieの利用にご同意いただける場合は「承諾する」を押してください。</p><button>承諾する</button> <button>利用しない</button> <a href="#k">詳細はこちら</a></div><div class="link"><a href="#t">欠席の連絡</a><a href="#g">行事予定表</a><a href="#q">給食の献立</a></div></div>""",
        "gone": ["本サイトは、閲覧状況を", "利用しない", "詳細はこちら"],
        "keep": ["欠席の連絡", "行事予定表", "給食の献立", "運動会のお知らせ", "若葉台小学校"],
        "unsure": False,
    },
    {
        "name": "weekly-ledger-subscribe-strip",
        "lang": "en",
        "html": """<style>body{margin:0;font:18px/1.55 Cambria,serif}.top{padding:14px;text-align:center;font-size:30px;border-bottom:1px solid #222}.story{max-width:660px;margin:auto;padding:16px 16px 200px}.fix{position:fixed;left:0;right:0;bottom:0;font:14px/1.5 Arial}.fix>div{padding:14px 30px}.offer{background:#0c3c26;color:#fff}.offer a{color:#cfc}.other{background:#fff;border-top:1px solid #aaa}</style>
<div class="top">The Wether Valley Ledger</div>
<div class="story"><h1>Bell ringers wanted, no experience needed</h1><p>The tower has six bells and, since Easter, only four ringers. The captain says anyone who can count to six is welcome.</p><p>Practice is on Wednesday evenings, followed by a slow descent of eighty-one steps.</p></div>
<div class="fix"><div class="other"><b>Your data, your say</b><br>Our advertisers would like to use cookies and device identifiers to show you relevant ads and measure whether they work. <button>That's OK</button> <button>Not today</button> <a href="#who">See who they are</a></div><div class="offer">You have read 3 of your 5 free stories this month. <a href="#sub">Subscribe for £1 a week</a></div></div>""",
        "gone": ["Your data, your say", "Our advertisers would like", "Not today", "See who they are"],
        "keep": ["3 of your 5 free stories", "Subscribe for £1 a week", "Bell ringers wanted", "The Wether Valley Ledger"],
        "unsure": False,
    },
    {
        "name": "how-we-use-cookies-legal",
        "lang": "en",
        "html": """<style>body{margin:0;font:16px/1.65 Arial}.head{padding:16px 30px;border-bottom:1px solid #ddd}.legal{max-width:760px;padding:10px 30px}.consent-status{background:#eef5ff;border:1px solid #9bd;padding:14px}</style>
<div class="head"><b>Quillfeather Printers</b> &nbsp; Services &nbsp; Prices</div>
<div class="legal"><h1>How this site uses cookies</h1><p>We would rather print than track. Still, some parts of the site need a cookie, and this page lists all of them.</p><div class="consent-status"><b>Your current choice</b><p>You have allowed necessary cookies only. You can change or withdraw your consent here at any time.</p><button>Change my consent</button> <button>Withdraw consent</button></div><h2>Necessary</h2><p>The upload form uses a cookie so that your artwork is not lost when the connection drops.</p><h2>Statistics</h2><p>If you agree, a cookie counts how many people open the price list. By clicking “Accept” in our banner you allow this one.</p><h2>Third parties</h2><p>There are none.</p></div>""",
        "gone": [],
        "keep": [
            "Your current choice",
            "You have allowed necessary cookies",
            "Withdraw consent",
            "How this site uses cookies",
            "There are none.",
        ],
        "unsure": False,
    },
    {
        "name": "cookiepolitik-svommehal",
        "lang": "da",
        "html": """<style>body{margin:0;font:16px/1.6 Arial}.b{background:#0aa;color:#fff;padding:14px 28px}.t{max-width:740px;padding:10px 28px}dt{font-weight:bold;margin-top:10px}</style>
<div class="b"><b>Svømmehallen Strandlyst</b> – Åbningstider – Hold – Priser</div>
<div class="t cookies-text"><h1>Cookiepolitik</h1><p>Når du besøger vores hjemmeside, gemmes der cookies på din computer. Her kan du læse, hvad de bruges til.</p><h2>Vi bruger disse cookies</h2><dl><dt>hold_valg</dt><dd>Husker, hvilket svømmehold du har kigget på. Slettes efter en uge.</dd><dt>statistik_id</dt><dd>Tæller antallet af besøg. Slettes efter et år.</dd></dl><h2>Sådan sletter du cookies</h2><p>Du kan altid slette cookies i din browser. Ved at bruge hjemmesiden accepterer du de nødvendige cookies.</p><p>Spørgsmål kan stilles i receptionen</p></div>""",
        "gone": [],
        "keep": [
            "Cookiepolitik",
            "Når du besøger vores hjemmeside",
            "hold_valg",
            "accepterer du de nødvendige",
            "stilles i receptionen",
        ],
        "unsure": False,
    },
    {
        "name": "design-system-anatomy",
        "lang": "en",
        "html": """<style>body{margin:0;font:16px/1.6 Helvetica}.crumb{padding:16px 40px;background:#fafafa;border-bottom:1px solid #ddd}.doc{padding:10px 40px;max-width:860px}.frame{position:relative;height:260px;border:8px solid #333;border-radius:12px;overflow:hidden;background:#dfe7ee;transform:translateZ(0)}.frame .gdpr-banner{position:fixed;left:0;right:0;bottom:0;background:#fff;padding:14px;font-size:14px}</style>
<div class="crumb">Causeway Design System / Patterns / Privacy prompt</div>
<div class="doc"><h1>Privacy prompt</h1><p>The privacy prompt asks people whether we may use optional cookies. It appears once and waits patiently.</p><h2>Preview</h2><div class="frame"><p style="padding:0 14px">Page content goes here</p><div class="gdpr-banner" role="dialog" aria-label="Privacy"><b>Cookies on [service name]</b><br>We'd like to set analytics cookies to understand how you use the service.<br><button>Accept analytics cookies</button> <button>Reject analytics cookies</button></div></div><h2>Anatomy</h2><ol><li>Title with the name of the service</li><li>One or two plain sentences</li><li>Two buttons of equal size</li></ol><h2>When not to use it</h2><p>Leave it out if your service sets only strictly necessary cookies.</p></div>""",
        "gone": [],
        "keep": [
            "Cookies on [service name]",
            "Reject analytics cookies",
            "Page content goes here",
            "Two buttons of equal size",
            "When not to use it",
        ],
        "unsure": False,
    },
    {
        "name": "set-cookie-tutorial",
        "lang": "en",
        "html": """<style>body{margin:0;font:17px/1.65 Georgia;background:#fcfcfc}.post{max-width:700px;margin:auto;padding:24px}pre{background:#1e1e1e;color:#e0e0e0;padding:14px;font-size:14px;overflow:auto}.cookie-warning{border:1px solid #d9a400;background:#fff8df;padding:12px 16px;font-size:16px}</style>
<div class="post"><p>Notes from the Boiler Room</p><h1>Session cookies without tears</h1><p>A server that wants to recognise a browser sends one header, and the browser returns the value with every later request.</p><pre>Set-Cookie: sid=8f2c; HttpOnly; Secure; SameSite=Lax; Path=/</pre><div class="cookie-warning"><b>Careful with third-party cookies</b><p>Most browsers now block them unless the visitor agrees. Do not build your login on top of them.</p></div><p>The HttpOnly flag hides the cookie from page code, which is what you want for anything secret.</p><p>If you store more than a session, you must ask for consent first. We will write that dialog in part two.</p></div>""",
        "gone": [],
        "keep": [
            "Careful with third-party cookies",
            "Most browsers now block them",
            "Session cookies without tears",
            "you must ask for consent first",
        ],
        "unsure": False,
    },
    {
        "name": "biscuiterie-popup",
        "lang": "fr",
        "html": """<style>body{margin:0;font:17px/1.55 Baskerville,serif;background:#fdf8ef}.x{padding:24px 40px;max-width:760px}#cookie-popup{position:fixed;right:24px;bottom:24px;width:300px;background:#fff;border:2px solid #a8652a;border-radius:10px;padding:18px}#cookie-popup button{background:#a8652a;color:#fff;border:0;padding:8px 14px}</style>
<div class="x"><b>Biscuiterie des Trois Moulins</b> &nbsp; Nos boîtes &nbsp; Nos boutiques<h1>Des biscuits au beurre depuis quatre générations</h1><p>La recette tient sur un carton : farine, beurre demi-sel, sucre roux, un œuf. Le reste est affaire de four et de patience.</p><p>Les visites de l'atelier ont lieu le mercredi matin, tablier fourni.</p></div>
<div id="cookie-popup" role="dialog"><b>Goûtez nos nouveaux cookies !</b><p>Noisette, caramel et fleur de sel : trois cookies offerts pour toute commande de plus de 30 €.</p><button>J'en profite</button> <a href="#non">Non merci</a></div>""",
        "gone": [],
        "keep": ["Goûtez nos nouveaux cookies", "trois cookies offerts", "J'en profite", "Biscuiterie des Trois Moulins"],
        "unsure": False,
    },
    {
        "name": "sju-sorters-kakor",
        "lang": "sv",
        "html": """<style>body{margin:0;font:18px/1.6 Georgia}.sida{max-width:680px;margin:auto;padding:22px}.kakor{background:#fbe9ef;padding:14px 18px;border-radius:8px}</style>
<div class="sida"><p>Kaffestunden hos Alva</p><h1>Sju sorters kakor till kalaset</h1><p>Förr skulle det finnas minst sju sorters småkakor på fatet, annars pratade grannarna. Här är mina egna favoriter.</p><div class="kakor" id="kakor"><b>Godkända kakor i vår familj</b><p>Vi använder smör i alla kakor, aldrig margarin. Hallongrottor, drömmar och schackrutor går alltid åt först.</p><button>Skriv ut receptet</button></div><h2>Drömmar</h2><p>Rör smör och socker vitt, tillsätt hjorthornssalt och mjöl. Grädda i låg värme i tjugo minuter.</p><p>Förvara kakorna i en plåtburk med smörpapper emellan.</p></div>""",
        "gone": [],
        "keep": ["Godkända kakor i vår familj", "Vi använder smör i alla", "Skriv ut receptet", "Sju sorters kakor"],
        "unsure": False,
    },
    {
        "name": "casto-kladene-dotazy",
        "lang": "cs",
        "html": """<style>body{margin:0;font:16px/1.6 Arial}.w{max-width:740px;margin:auto;padding:20px}.q{border-top:1px solid #ccc;padding:6px 0}.q h3{margin:8px 0}</style>
<div class="w"><p>Kino Světlo – nápověda</p><h1>Často kladené dotazy</h1><p>Než zavoláte do pokladny, podívejte se, jestli tu není odpověď.</p><div class="q"><h3>Jak dlouho platí rezervace?</h3><p>Rezervované vstupenky je nutné vyzvednout nejpozději půl hodiny před začátkem filmu.</p></div><div class="q cookie-info"><h3>Proč web používá cookies?</h3><p>Soubory cookie potřebujeme, aby si web pamatoval vybraná sedadla. Souhlas můžete kdykoli odvolat na stránce <a href="#n">Nastavení cookies</a>.</p></div><div class="q"><h3>Mohu do sálu s kočárkem?</h3><p>Ano, u bočního vchodu je rampa a vyhrazené místo.</p></div></div>""",
        "gone": [],
        "keep": ["Proč web používá cookies?", "Souhlas můžete kdykoli odvolat", "Nastavení cookies", "Mohu do sálu"],
        "unsure": False,
    },
    {
        "name": "gdpr-guide-sticky-contents",
        "lang": "en",
        "html": """<style>body{margin:0;font:17px/1.6 Arial}.jump{position:sticky;top:0;background:#fff;border-bottom:2px solid #333;padding:12px 30px;font-size:14px}.jump a{margin-right:16px}.g{max-width:760px;padding:10px 30px}</style>
<div style="padding:12px 30px"><b>Small Charity Toolbox</b></div>
<div class="jump consent-nav"><b>On this page:</b> <a href="#1">Do I need consent?</a><a href="#2">Cookies</a><a href="#3">Asking properly</a><a href="#4">Keeping records</a></div>
<div class="g"><h1>Consent for beginners</h1><h2>When it applies</h2><p>You need consent for newsletters, for photographs of volunteers and for any cookie that is not essential.</p><h2>What about the website?</h2><p>If your site only remembers a shopping basket, you do not have to ask. If it counts visitors with an outside service, you do.</p><h2>How to word the question</h2><p>Say what you want, why you want it and how to say no. Avoid “by continuing to use this site you agree”.</p><h2>Paperwork</h2><p>Write down who agreed, when, and to which wording.</p></div>""",
        "gone": [],
        "keep": ["Do I need consent?", "Keeping records", "Consent for beginners", "by continuing to use this site"],
        "unsure": False,
    },
    {
        "name": "hyeonjang-hakseup-dongui",
        "lang": "ko",
        "html": """<style>body{margin:0;font:16px/1.7 'Malgun Gothic',sans-serif}.w{max-width:700px;margin:auto;padding:20px}.agree-box{border:1px solid #555;padding:16px 20px;background:#fafafa}</style>
<div class="w"><p>햇살초등학교 가정통신문</p><h1>갯벌 현장체험학습 안내</h1><p>4학년 학생들이 5월 20일에 갯벌 체험을 다녀옵니다. 갈아입을 옷과 장화를 준비해 주세요.</p><p>버스는 오전 8시 30분에 정문에서 출발하며, 오후 4시에 돌아올 예정입니다.</p><div class="agree-box"><h2>보호자 동의서</h2><p>본인은 자녀의 체험학습 참가와 보험 가입을 위한 개인정보 수집 및 이용에 동의합니다.</p><label><input type="radio" name="a"> 동의함</label> <label><input type="radio" name="a"> 동의하지 않음</label><p><button>제출하기</button></p></div><p>문의는 담임 선생님께 해 주세요.</p></div>""",
        "gone": [],
        "keep": ["보호자 동의서", "개인정보 수집 및 이용에", "동의하지 않음", "갯벌 현장체험학습 안내"],
        "unsure": False,
    },
    {
        "name": "hearing-trial-open-dialog",
        "lang": "en",
        "html": """<style>body{margin:0;font:16px/1.55 Verdana;background:#f7f9fb}.c{padding:20px 36px;max-width:720px}dialog{width:540px;border:1px solid #345;border-radius:4px;padding:24px;position:fixed;top:70px;box-shadow:0 0 0 4000px #1239}</style>
<div class="c"><b>Marsh Lane Hearing Clinic</b><h1>Trial of a new listening test</h1><p>The new test uses recorded birdsong instead of beeps. We want to know whether it is less tiring.</p><p>Volunteers come in twice, a month apart, and receive a travel voucher.</p></div>
<dialog open aria-label="Consent"><h2>Your consent</h2><p>We value your privacy. Recordings of your answers are stored securely for five years and are seen only by the study team. Taking part is voluntary, and refusing will not affect your care.</p><p><label><input type="checkbox"> Store my recordings</label></p><p><label><input type="checkbox"> Contact me about later studies</label></p><button>Accept and continue to the test</button> <button>Decline to take part</button></dialog>""",
        "gone": [],
        "keep": ["We value your privacy", "Store my recordings", "Decline to take part", "Trial of a new listening test"],
        "unsure": False,
    },
    {
        "name": "tide-letter-signup",
        "lang": "en",
        "html": """<style>body{margin:0;font:18px/1.6 Georgia}.b{max-width:640px;margin:auto;padding:24px}.modal-backdrop{position:fixed;inset:0;background:#123b}.modal{position:fixed;left:50%;top:45%;transform:translate(-50%,-50%);background:#fff;width:430px;padding:30px;text-align:center}.modal .close{position:absolute;right:14px;top:6px;text-decoration:none;font-size:22px}</style>
<div class="b"><p>Rockpool Diary</p><h1>What the storm left behind</h1><p>The beach was a metre lower this morning, and a ship's timber I had never seen lay across the slipway.</p><p>By noon the tide had taken half of it back.</p></div>
<div class="modal-backdrop"></div><div class="modal" role="dialog"><a class="close" href="#c">×</a><h2>One letter a month</h2><p>Tides, finds and the occasional recipe. We respect your privacy, never share your address, and you can unsubscribe whenever you like.</p><input placeholder="Your address"> <button>Sign me up</button><p><a href="#pp">Privacy policy</a></p></div>""",
        "gone": [],
        "keep": ["One letter a month", "We respect your privacy", "Sign me up", "What the storm left behind"],
        "unsure": False,
    },
    {
        "name": "nalivki-vozrast",
        "lang": "ru",
        "html": """<style>body{margin:0;font:16px/1.6 Arial;background:#fbf5ee}.p{padding:20px 34px;max-width:760px}.gate{position:fixed;inset:0;background:rgba(50,10,20,.85);color:#fff;display:flex;flex-direction:column;align-items:center;justify-content:center;text-align:center}.gate button{padding:12px 26px;margin:6px}</style>
<div class="p"><b>Винокурня «Рябиновый двор»</b><h1>Настойки на лесных ягодах</h1><p>Мы собираем рябину после первых заморозков, когда она теряет горечь, и настаиваем её четыре месяца.</p><p>Экскурсии по винокурне проходят каждую субботу в полдень.</p></div>
<div class="gate" id="accept-overlay"><h2>Вам уже исполнилось 18 лет?</h2><p>Сайт содержит информацию об алкогольной продукции. Нажимая «Да», вы подтверждаете свой возраст и соглашаетесь с правилами сайта.</p><div><button>Да, мне есть 18</button><button>Нет, выйти</button></div></div>""",
        "gone": [],
        "keep": ["Вам уже исполнилось 18 лет?", "Сайт содержит информацию", "Нет, выйти", "Настойки на лесных ягодах"],
        "unsure": False,
    },
    {
        "name": "klompen-verzendland",
        "lang": "nl",
        "html": """<style>body{margin:0;font:16px/1.5 'Segoe UI',Arial}.k{display:flex;gap:20px;padding:16px 30px;background:#ffb000}.k b{flex:1}.t{padding:10px 30px;max-width:760px}.keuze{position:fixed;top:90px;right:30px;width:310px;background:#fff;border:1px solid #888;padding:18px;box-shadow:0 6px 20px #0004}</style>
<div class="k"><b>Klompenmakerij De Els</b><span>Dames</span><span>Heren</span><span>Winkelmand</span></div>
<div class="t"><h1>Klompen van wilgenhout</h1><p>Licht, warm en waterdicht. Een goede klomp gaat bij dagelijks gebruik ongeveer twee jaar mee.</p><p>Kies een maat groter dan uw schoenmaat, dan past er een wollen sok bij.</p><p>Tuinklomp naturel, € 34,95</p></div>
<div class="keuze" role="dialog" aria-label="Voorkeuren"><b>Waar mogen we bezorgen?</b><p>Kies uw land en taal. Prijzen en verzendkosten passen we daarop aan. We onthouden uw voorkeur voor de volgende keer.</p><select><option>Nederland</option><option>België</option></select><p><button>Voorkeur opslaan</button> <a href="#s">Sluiten</a></p></div>""",
        "gone": [],
        "keep": ["Waar mogen we bezorgen?", "Kies uw land en taal", "Voorkeur opslaan", "Klompen van wilgenhout"],
        "unsure": False,
    },
    {
        "name": "kiln-share-terms-bar",
        "lang": "en",
        "html": """<style>body{margin:0;font:16px/1.5 system-ui}.f{max-width:480px;margin:30px auto 160px}.f input{display:block;width:100%;box-sizing:border-box;padding:10px;margin:8px 0}.accept-bar{position:fixed;bottom:0;left:0;right:0;background:#fff;border-top:1px solid #bbb;padding:16px 30px;text-align:center}</style>
<div class="f"><b>Kilnshare</b><h1>Create your potter's account</h1><p>Book space in a kiln near you and pay only for the shelf you use.</p><p>Firings are listed a week ahead, with their temperature and cooling time.</p><input placeholder="Name"><input placeholder="Choose a password" type="password"></div>
<div class="accept-bar"><p>By continuing you accept the terms of service and the privacy notice, and confirm that your clay is free of metal.</p><button>Agree and create account</button> <a href="#t">Read the terms</a></div>""",
        "gone": [],
        "keep": ["By continuing you accept", "Agree and create account", "Read the terms", "Create your potter's account"],
        "unsure": False,
    },
    {
        "name": "ustawienia-prywatnosci-konto",
        "lang": "pl",
        "html": """<style>body{margin:0;font:16px/1.55 Arial}.m{padding:14px 30px;background:#2d2d44;color:#fff}.w{max-width:680px;padding:10px 30px}.wiersz{display:flex;justify-content:space-between;border:1px solid #ccc;padding:12px;margin:8px 0}</style>
<div class="m"><b>Szachownica Klub</b> – partie, turnieje, ranking</div>
<div class="w privacy-settings"><h1>Ustawienia prywatności</h1><p>Zdecyduj, co widzą inni gracze i jakie dane możemy zapisywać w Twojej przeglądarce.</p><p>Zmiany zapisujemy od razu po naciśnięciu przycisku na dole strony.</p><div class="wiersz"><span>Pokazuj mój ranking znajomym</span><input type="checkbox" checked></div><div class="wiersz"><span>Zgoda na analityczne pliki cookie</span><input type="checkbox"></div><div class="wiersz"><span>Zgoda na marketingowe pliki cookie</span><input type="checkbox"></div><button>Zapisz ustawienia</button><p>Chcesz odejść? Usuń konto</p></div>""",
        "gone": [],
        "keep": ["Ustawienia prywatności", "Zgoda na analityczne", "Pokazuj mój ranking", "Zapisz ustawienia", "Chcesz odejść?"],
        "unsure": False,
    },
    {
        "name": "news-on-consent-ruling",
        "lang": "en",
        "html": """<style>body{margin:0;font:18px/1.55 Georgia}.n{padding:12px 30px;border-bottom:4px solid #111;font-size:26px}.a{max-width:680px;margin:auto;padding:12px}figure{margin:20px 0;border:1px solid #888}figure .shot{background:#0b0b0b;color:#fff;padding:16px;font:14px/1.5 Arial}figcaption{padding:8px;font-size:14px;color:#555}</style>
<div class="n">Northmoor Courier</div>
<div class="a"><h1>Court calls travel site's cookie pop-up misleading</h1><p>Judges ruled on Friday that a box with a bright “yes” and a hidden “no” does not count as free consent.</p><figure><div class="shot" role="img">We and our 800 partners store cookies on your device. <u>ACCEPT AND CLOSE</u> <span style="color:#555">other options</span></div><figcaption>The banner as it looked last spring, redrawn by our graphics desk</figcaption></figure><p>The company must now ask all visitors again. It said it was studying the judgment.</p><p>A consumer group called the ruling overdue and wants the same test applied to newspapers, including this one.</p></div>""",
        "gone": [],
        "keep": ["We and our 800 partners", "ACCEPT AND CLOSE", "The banner as it looked", "must now ask all visitors"],
        "unsure": False,
    },
    {
        "name": "itr-takhfidat-malafat",
        "lang": "ar",
        "html": """<div dir="rtl" style="font:17px/1.8 Tahoma,Arial"><div style="padding:16px 30px;border-bottom:1px solid #caa"><b>دار الياسمين للعطور</b> &nbsp; عطور &nbsp; بخور &nbsp; السلة (٠)</div>
<div style="padding:10px 30px;max-width:740px"><h1>عطر المساء</h1><p>مزيج من الياسمين والعنبر وخشب الصندل، يدوم على البشرة أكثر من ثماني ساعات.</p><p>نحضّر الزجاجات يدوياً في ورشتنا الصغيرة، ونغلّفها بورق معاد تدويره.</p><p>زجاجة ٥٠ مل</p></div>
<div style="position:fixed;right:30px;bottom:30px;width:360px;background:#5c1a3b;color:#fff;padding:20px;border-radius:10px"><b>خصم ١٥٪ على طلبك الأول</b><br>استخدم الرمز «ياسمين» عند الدفع. وبمتابعة التصفح فإنك توافق على استخدامنا لملفات الارتباط. <br><button>حسناً</button></div></div>""",
        "gone": ["توافق على استخدامنا لملفات الارتباط"],
        "keep": ["خصم ١٥٪ على طلبك الأول", "استخدم الرمز", "دار الياسمين للعطور", "عطر المساء"],
        "unsure": True,
    },
    {
        "name": "orchard-diary-inline-note",
        "lang": "en",
        "html": """<style>body{margin:0;font:18px/1.65 Georgia}.e{max-width:640px;margin:auto;padding:24px}.note{border-top:1px solid #aaa;border-bottom:1px solid #aaa;padding:10px 0;font-style:italic}</style>
<div class="e"><p>Orchard diary, week 41</p><h1>The last of the russets</h1><p>We picked until the light went. The russets are small this year but sweet, and they will keep until March if the mice allow it.</p><p class="note">A word on housekeeping: these pages use a cookie to count visits, and reading on means you don't mind.</p><p>Tomorrow the press comes. It takes a barrow of apples to fill eleven bottles, and most of an afternoon to clean up.</p><p>Windfalls are free at the gate</p></div>""",
        "gone": ["these pages use a cookie"],
        "keep": ["The last of the russets", "Tomorrow the press comes", "Windfalls are free", "We picked until"],
        "unsure": True,
    },
    {
        "name": "slotted-page-in-shadow",
        "lang": "en",
        "html": """<style>body{margin:0;font:16px/1.6 Arial}</style>
<page-frame><template shadowrootmode="open"><style>.in{padding:20px 36px;max-width:760px}.tail{background:#e6eef0;padding:16px 36px;font-size:14px}</style><div class="in"><slot></slot></div><div class="tail"><p>Desk hours: weekdays 9 to 4. This service runs on cookies; staying signed in counts as your agreement. Lost your card? Tell the desk at once. <button>Understood</button></p></div></template>
<b>Tollgate Reading Room</b><h1>Your loans</h1><p>You have two books at home. Both can be renewed once more, unless another reader has asked for them.</p><p>We no longer charge fines, but we do send increasingly sad postcards.</p><p>Atlas of Small Islands, due 9 June</p></page-frame>""",
        "gone": ["This service runs on cookies"],
        "keep": ["Desk hours: weekdays", "Lost your card?", "Tollgate Reading Room", "Atlas of Small Islands"],
        "unsure": True,
    },
    {
        "name": "pay-or-ads-choice",
        "lang": "en",
        "html": """<style>body{margin:0;font:18px/1.55 Georgia}.m{padding:14px 30px;border-bottom:1px solid #333;font-size:28px}.s{max-width:680px;padding:10px 30px}.wall{position:fixed;inset:auto 0 0 0;height:300px;background:#fff;border-top:6px solid #a33;padding:20px 30px;box-sizing:border-box;font:15px/1.5 Arial;display:grid;grid-template-columns:1fr 1fr;gap:30px}</style>
<div class="m">The Causey Examiner</div>
<div class="s"><h1>Library van to visit hill farms again</h1><p>After three years in a shed, the mobile library is back on the road with new tyres and an old driver.</p><p>It carries nine hundred books, a kettle and a very small table.</p></div>
<div class="wall"><div><h3>Read with advertising</h3><p>Free of charge. You agree that we and our partners use cookies and profiles to pay for our journalism.</p><button>Agree and read on</button></div><div><h3>Read with a subscription</h3><p>£3.50 a month, no advertising and no tracking. Cancel whenever you wish.</p><button>Subscribe now</button></div></div>""",
        "gone": ["You agree that we and our partners", "Agree and read on"],
        "keep": ["The Causey Examiner", "Library van to visit", "a kettle and a very small table"],
        "unsure": True,
    },
    {
        "name": "policy-update-bar",
        "lang": "en",
        "html": """<style>body{margin:0;font:16px/1.55 Arial}.t{padding:16px 32px;background:#27435a;color:#fff}.c{padding:10px 32px;max-width:740px}.upd{background:#eaf1f6;border-bottom:1px solid #9ab;padding:12px 32px;font-size:14px}</style>
<div class="t"><b>Osprey Mooring Club</b> &nbsp; Berths &nbsp; Weather &nbsp; Members</div>
<div class="upd">We have updated our privacy policy. It now explains how long we keep berth records and which data we store on your device. <a href="#w">What has changed</a> <button>Dismiss</button></div>
<div class="c"><h1>Lift-out dates for the winter</h1><p>The crane is booked for the last two Saturdays in October. Please have your mast down by eight in the morning.</p><p>Boats that stay afloat need a second set of lines and someone ashore with a key.</p><p>Harbour office: channel 12</p></div>""",
        "gone": ["We have updated our privacy policy", "What has changed"],
        "keep": ["Osprey Mooring Club", "Lift-out dates for the winter", "Harbour office: channel 12"],
        "unsure": True,
    },
]
