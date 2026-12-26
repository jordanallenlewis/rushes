"""Which boxes of a page are nothing but a cookie notice (``rushes.cards_browser._page``).

A box goes only when all it holds belongs to a notice and it stands where notices stand. Every sentence, every link and
every button in it is held against words notices use; one that says something else keeps the box, and then a smaller box
inside it may still go: the strip in the head of a shop, not the head. Its name decides nothing by itself. Nothing is
pressed, so nothing is accepted.

Where a box may stand:

- over the page (fixed, or a dialog that floats): anywhere, except in an article about cookies, which may show one;
- at an edge (sticky): outside ``main``, ``article`` and other parts of the text;
- in the flow of the page: there it also needs an answer to give, a name or a role that says what it is (or two answers, to
  accept and to refuse), and a place before or after the text, not in the middle of it or under a heading about cookies.

What looks like a notice and stays is said (``left``): the person sees it, and is told that it may be one.

Invariants:
- What stands beside a notice stays. Test: tests/test_page_notices.py::test_only_the_strip_goes_and_what_stands_beside_it_stays
- A box that may be the page itself stays whole and is said. Test: tests/test_page_notices.py::test_what_may_be_the_page_itself_stays_whole
- On the drawn pages no text of a page is lost, and a notice that stays is said. Test: tests/test_page_notices.py::test_drawn_pages
"""

from __future__ import annotations

# ruff: noqa: E501 - lists of words
# Parts of words, by language: JavaScript patterns, matched without case. A word that is short or has another meaning stands
# between ‹ and ›: only as a whole word.
COOKIE = {
    "en": "cookie",
    "fr": "traceur|témoins? de (connexion|navigation)",
    "sv": "‹kakor(na)?›|‹kakfil",
    "no, da": "informasjonskaps|infokaps",
    "pl": "ciastecz",
    "cs, sk": "‹soubor\\p{L}* cookie",
    "fi": "eväste",
    "tr": "çerez",
    "hu": "‹süti",
    "ro": "module cookie",
    "hr, sr, sl": "kolačić|piškotk|колачић",
    "bg": "бисквитк",
    "lt, lv, et": "slapuk|sīkdat|küpsis",
    "ru, uk": "куки|кукі",
    "ja, zh, ko": "クッキー|小型文本文件|쿠키",
    "ar, fa": "ملفات (تعريف )?ال?ارتباط|كوكيز|کوکی",
    "he": "עוגיות|קובצי cookie",
    "th, hi": "คุกกี้|कुकी",
}
USE = {
    "en": "‹(us(e|es|ing|age)|sets?|stor(e|es|ed|ing)|plac(e|es|ing)|need(s)?|run(s)? on|works? with|helps?|rel(y|ies) on)›",
    "de": "verwend|helfen|hilft|‹nutz|einsatz|einsetz|‹setz(t|en)›|gebrauch",
    "fr": "utilis|‹aide(nt)?›|‹dépos|recour|‹emploi",
    "es, pt, ca": "utiliz|utilitz|‹ayuda|‹ajuda|‹usa(mos|n|r|ndo)?›|‹uso›|emplea|recorre",
    "it": "utilizz|aiutano|‹usa(no|re)?›|‹usiamo›|‹uso›|impieg",
    "nl": "gebruik|helpen|‹plaats|maakt? gebruik",
    "sv": "använd|hjälper",
    "no, da": "‹bruk|hjelper|hjælper|benytt|‹bruger|anvend",
    "fi": "käyt|autta",
    "pl": "używa|pomaga|korzyst|stosuj|wykorzyst",
    "cs, sk": "použív|pomáha|využív",
    "hu": "haszn|segít|alkalmaz",
    "ro": "folos",
    "tr": "kullan|yardımcı",
    "hr, sr, sl": "korist|uporablj",
    "lt, lv, et": "naudoj|izmanto|kasuta",
    "ru, uk, bg": "использ|помога|допомаг|примен|використ|застосов|използв",
    "el": "χρησιμοπο|βοηθ|χρήση",
    "ja, zh, ko": "使用|役立|帮助|幫助|도움|利用|使って|用いて|사용|이용",
    "ar, fa": "ستخدم|استخدام|استفاده|تساعد",
    "he": "משתמש|שימוש|נעזר|עוזר",
    "vi, id, th, hi": "sử dụng|menggunakan|ใช้|उपयोग",
}
# giving or refusing leave; on a button this is the answer
ANSWER = {
    "en": "‹(accept|agree|allow|enable|reject|decline|refuse|deny|disagree|consent)(ed|s)?›",
    "de": "akzept|annehm|zustimm|einverstanden|ablehn|erlaub|zulassen|verweiger",
    "fr": "accept|refus|‹autoris|consens|consent|d'accord|tout rejeter",
    "es, pt, ca": "acept|aceit|rechaz|rejeit|recus|‹permit|concord|consint|consien|‹de acuerdo›|accept|rebutj",
    "it": "accett|rifiut|consent|acconsent|‹nega›",
    "nl": "accept|akkoord|toestaan|toestemm|weiger|afwijz",
    "sv": "godkänn|accept|avvisa|‹neka|tillåt|samtyck",
    "no, da": "godta|godkend|aksept|accept|avvis|afvis|tillat|tillad|samtyk",
    "fi": "hyväksy|hylkää|salli|kiellä|suostu",
    "pl": "akcept|zgadz|‹zgod|‹zgód|odrzu|zezw|wyraż",
    "cs, sk": "přij[mí]|souhlas|odmít|povolit|prij[aí]|súhlas",
    "hu": "elfogad|elutasít|engedély|hozzájárul",
    "ro": "accept|refuz|respinge",
    "tr": "kabul|reddet|izin ver|‹onayl",
    "hr, sr, sl": "prihva|odbij|slažem|sprejm|zavrn",
    "lt, lv, et": "sutink|piekrīt|nõustu",
    "ru, uk, bg": "принима|принять|соглас|отклон|разреш|прийня|приймаю|погодж|згод|відхил|дозвол|приема|съглас",
    "el": "αποδ[έο]χ|αποδοχή|συμφων|απ[όο]ρρ[ιί]|συναιν|συγκατ",
    "ja, zh, ko": "同意|承諾|許可|拒否|受け入れ|承認|接受|允许|允許|拒绝|拒絕|동의|수락|거부|허용",
    "ar, fa": "موافق|أوافق|اوافق|توافق|قبول|أقبل|اقبل|رفض|السماح|پذیر",
    "he": "אישור|מאשר|מסכימ|קבל|קבלת|לאשר|דחה|דחיי?ת|סירוב|הסכמ",
    "vi, id, th, hi": "đồng ý|chấp nhận|từ chối|setuju|terima|tolak|ยอมรับ|ปฏิเสธ|स्वीकार",
}
# leave as such: a study and a boat trip ask for it too, so without cookies it needs one of ``TRACK`` beside it
CONSENT = "consent|gdpr|dsgvo|einwillig|rgpd|consens|consentim|toestemm|samtyk|samtyck|permission"
TRACK = "track|advertis|personali[sz]ed (ads|content)|werbung|publicit|publicid|pubblicit|endgerät|(on|from) (your|a|the) device|advertenti|annons|reklam"
# short words that close a notice, or lead on in it: only as the whole text of a button or a link
SHORT = {
    "en": "ok(ay)?|got it|((view|see|show|list of)( (all|our|the))? |our \\d+ |all \\d+ )?(partners|vendors)( \\(vendors\\))?|(i )?understand|understood|not (today|now)|neither|both|about|how we use (them|these|your data)|(no )?(only|just) what'?s? (is )?needed|turn (them|these|it|all)( all)? (down|off|on)|(do not|don't) sell( or share)? my (personal )?(information|data)|close( (this )?(notice|banner|message|window|dialog))?|dismiss|continue( to (the )?(site|website|page))?|continue without .*|hide( this)?( message| notice)?|no,? thanks|no|yes|sure|fine( by me| with me)?|that'?s (fine|ok(ay)?)|alright|necessary( only)?|essential( only)?|(only|just)( the)?( strictly)? (necessary|essential|required)( ones)?|(strictly )?(necessary|essential|required)|"
    "(manage|change|choose|set|edit|review|show|view|open|see|adjust|update|customi[sz]e|save|confirm|more)( (my|your|the|privacy|consent|all|these|and close))*( (settings?|options?|preferences?|choices?|selection|purposes?|details|partners|vendors))?( (and|&) (close|exit|continue))?|(privacy|consent|advanced|my|more|your|all)? ?(settings?|options?|preferences?|choices?|purposes?|details|information|info)|customi[sz]e|(learn|read|find out|tell me|show) more( about (this|it))?( (and|or) (customi[sz]e|choose|manage|set up))?|let me (choose|decide|pick)|"
    "(functional|statistic(s|al)?|analytic(s|al)?|performance|marketing|preferences|advertising|targeting|personali[sz]ation|measurement|comfort|social media|security|unclassified|third part(y|ies)|always (on|active)|on|off|active|inactive)|here|this page|save|confirm",
    "de": "ok|verstanden|((liste|alle|unsere)( (der|unserer))? )?(partner|anbieter)( anzeigen| ansehen)?|alles klar|in ordnung|ja|nein|nein,? danke|schließen|weiter|fortfahren|weiter ohne .*|(nur )?(technisch )?(notwendige|erforderliche|essenzielle|nötige)|(cookie-?|datenschutz-?|privatsphäre-?|individuelle |weitere |erweiterte )?(einstellungen|optionen|auswahl|informationen|details)( (ändern|anpassen|verwalten|speichern|bestätigen|anzeigen|öffnen))?|anpassen|(auswahl|einstellungen) .*|speichern|bestätigen|ablehnen|(mehr|weitere) (erfahren|infos?|informationen|details|dazu)|mehr|details( (an)?zeigen)?|hier|notwendig|essenziell|erforderlich|funktional|funktionell|statistik(en)?|marketing|präferenzen|komfort|analyse|werbung|externe medien|immer aktiv|leistung|zwecke( und partner)?( anzeigen)?|selbst (wählen|entscheiden)",
    "fr": "ok|j'ai compris|(voir |liste (de |des )?)(nos )?partenaires|compris|d'accord|oui|non|non merci|fermer|continuer|continuer sans .*|(je )?(personnaliser|paramétrer|configurer|choisir|choisis)( mes choix| les cookies)?|(gérer|modifier|voir|enregistrer|définir)( (mes|les|vos|ces))? (préférences|choix|options|paramètres|détails)|(paramètres|préférences|options|détails|réglages)( .{0,20})?|(en )?savoir plus|plus d'(infos?|informations?|options)|ici|gérer mes (témoins|traceurs)|nécessaires?|(strictement )?nécessaires?( uniquement)?|fonctionnels?|statistiques?|marketing|mesure d'audience|publicité|performance|analytiques?|toujours actif|valider|enregistrer",
    "es": "ok|vale|(ver |lista de )((nuestros|los|todos los) )?(socios|proveedores)|entendido|de acuerdo|sí|no|no,? gracias|cerrar|continuar|continuar sin .*|seguir( navegando)?|configurar(las)?|configuración|personalizar|ajustes|preferencias|opciones|(gestionar|cambiar|ver|guardar|administrar)( (mis|las|sus|tus))? (preferencias|opciones|ajustes|detalles|configuración|selección)|más (información|info|detalles|opciones)|(leer|saber|ver) más|aquí|necesarias|de (análisis|publicidad|marketing|preferencias|rendimiento)|(solo|sólo|solamente)( las)? (necesarias|esenciales|técnicas)|técnicas|funcionales|estadísticas|analíticas|marketing|publicidad|rendimiento|siempre activas?|guardar|detalles",
    "it": "ok|va bene|ho capito|capito|sì|no|no,? grazie|chiudi|continua|continua senza .*|prosegui|personalizza|impostazioni|preferenze|opzioni|(gestisci|modifica|mostra|salva|scegli)( (le|i|mie))* (preferenze|opzioni|impostazioni|dettagli|scelte|selezione)|informazioni|scopri di più e .{0,20}|(maggiori|più|altre|ulteriori) (informazioni|info|dettagli|opzioni)|(leggi|scopri|saperne) (di )?più|qui|necessari|solo (i )?(necessari|tecnici|essenziali)|tecnici|funzionali|statistic(i|he)|analitici|marketing|prestazioni|sempre attiv[oi]|salva|informativa|dettagli",
    "pt": "ok|entendi|percebi|compreendi|sim|não|não,? obrigad[oa]|fechar|continuar|continuar sem .*|prosseguir|personalizar|configurar|configurações|definições|preferências|opções|(gerir|gerenciar|alterar|ver|guardar|salvar)( (as|minhas|suas))* (preferências|opções|definições|configurações|detalhes|escolhas)|(mais|outras) (informações|opções|detalhes)|(saiba|saber|ler|leia) mais|aqui|necessários|(só|apenas|somente)( os)? (necessários|essenciais)|funcionais|estatístic[ao]s|analíticos|marketing|publicidade|desempenho|sempre ativ[oa]s?|guardar|salvar|detalhes",
    "nl": "ok(é)?|begrepen|ik begrijp het|duidelijk|prima|ja|nee|nee,? (bedankt|dank je)|sluiten|sluit|doorgaan|verder( zonder .*)?|(zelf )?(instellen|kiezen|aanpassen)|instellingen|voorkeuren|opties|(mijn |cookie|privacy)?(instellingen|voorkeuren|keuzes?)( (aanpassen|wijzigen|beheren|opslaan|bekijken))?|meer( (info|informatie|weten|lezen|opties|details))?|lees (meer|verder)|hier|noodzakelijk|liever niet|(alleen )?(noodzakelijke|functionele|nodige)|functioneel|statistieken?|analytisch|marketing|prestaties|altijd (aan|actief)|opslaan|bevestigen|details( tonen)?",
    "sv": "ok|okej|jag förstår|uppfattat|ja|nej|nej,? tack|stäng|fortsätt( utan .*)?|anpassa|inställningar|val|alternativ|(ändra|hantera|spara|visa)( (mina|dina))? (inställningar|val|alternativ|detaljer)|mer (information|info)|läs mer|här|(endast|bara) nödvändiga|välj( själv)?|nödvändiga?|funktionella|funktion|statistik|analys|marknadsföring|alltid (på|aktiv)|spara|detaljer",
    "no": "ok|okei|jeg forstår|forstått|skjønner|den er grei|greit|ja|nei|nei,? takk|lukk|fortsett( uten .*)?|tilpass|innstillinger|valg|alternativer|(endre|administrer|lagre|vis|velg)( (mine|dine))? (innstillinger|valg|detaljer)|mer (informasjon|info)|les mer|her|(kun|bare)( de)? nødvendige|nødvendige?|funksjonelle|statistikk|analyse|markedsføring|alltid (på|aktiv)|lagre|detaljer",
    "da": "ok|okay|hvad siger jeg ja til|jeg forstår|forstået|det er fint|fint|ja|nej|nej,? tak|luk|fortsæt( uden .*)?|tilpas|indstillinger|valg|muligheder|(ændr|administrer|gem|vis|vælg)( (mine|dine))? (indstillinger|valg|detaljer|præferencer)|mere (information|info)|læs mere|her|(kun|bare)( de)? nødvendige|nødvendige?|funktionelle|statistik|marketing|altid (aktiv|slået til)|gem|detaljer|præferencer",
    "fi": "ok|selvä|ymmärrän|kyllä|ei|ei kiitos|sulje|jatka( ilman .*)?|mukauta|asetukset|valinnat|(muuta|hallitse|tallenna|näytä)( \\p{L}+)? ?(asetukset|asetuksia|valinnat|valintoja|tiedot)?|lisätietoja|lue lisää|täällä|täältä|tästä|(vain )?(välttämättömät|pakolliset)|toiminnalliset|tilastot|markkinointi|analytiikka|suorituskyky|aina (päällä|käytössä)|tiedot",
    "pl": "ok|przejdź (dalej|do (serwisu|strony))|rozumiem|w porządku|tak|nie|nie,? dziękuję|zamknij|dalej|kontynuuj( bez .*)?|dostosuj|ustawienia|opcje|(zmień|zarządzaj|zapisz|pokaż|przejdź do)( \\p{L}+)? ?(ustawieni[ae]\\p{L}*|wybór|preferencj\\p{L}+|szczegóły|opcj\\p{L}+)?|więcej( (informacji|opcji))?|dowiedz się więcej|czytaj więcej|tutaj|(tylko )?niezbędne|funkcjonalne|statystyczne|statystyka|analityczne|marketingowe|marketing|wydajnościowe|wydajność|zawsze (aktywne|włączone)|szczegóły|preferencje",
    "cs": "ok|rozumím|v pořádku|jasně|ano|ne|ne,? děkuji|zavřít|pokračovat( bez .*)?|přizpůsobit|upravit|nastavení|možnosti|(změnit|spravovat|uložit|zobrazit|upravit|podrobné)( \\p{L}+)? ?(nastavení|volby|předvolby|podrobnosti|možnosti)?|více( informací| možností)?|další informace|zjistit více|číst více|zde|(jen|pouze) (nezbytné|nutné|technické)|nezbytné|nutné|technické|funkční|statistické|analytické|marketingové|marketing|výkonnostní|výkon|vždy (aktivní|zapnuto)|podrobnosti|předvolby",
    "hu": "ok|oké|rendben|értem|megértettem|igen|nem|nem,? köszönöm|bezár(ás|om)?|tovább|folytat(ás|om)|testreszab(ás|om)|beállítások( .{0,20})?|részletek|lehetőségek|további (információk?|részletek|tudnivalók|beállítások)|tudj meg többet|(bővebben|több)( információ)?|itt|(csak a )?(szükségesek?|feltétlenül szükségesek|elengedhetetlenek)|működési|funkcionális|statisztikai?|marketing|mindig aktív|mentés",
    "ro": "ok|am înțeles|da|nu|închide|continuă|personalizează|setări|opțiuni|(mai multe )?(informații|detalii)|află mai multe|aici|(doar )?(necesare|cele necesare)|salvează",
    "tr": "tamam|anladım|evet|hayır|kapat|devam( et)?|özelleştir|ayarlar(ı .{0,12})?|seçenekler|tercihler(im)?|seçim(im|ler)\\p{L}*( .{0,12})?|(daha )?fazla( bilgi)?|detaylar|ayrıntılar|daha fazla (bilgi|seçenek)|buraya?|(yalnızca|sadece) (gerekli|zorunlu)( olanlar)?|zorunlu|gerekli|işlevsel|istatistik|analitik|pazarlama|her zaman (açık|aktif)|performans|(reklam ve )?hedefleme|kaydet",
    "ru": "ок|ok|хорошо|понятно|ясно|я понимаю|да|нет|нет,? спасибо|закрыть|продолжить( без .*)?|далее|настроить|настройки( .{0,20})?|параметры|подробнее|(узнать|прочитать) (больше|подробнее)|подробности|здесь|(только )?(необходимые|обязательные)|функциональные|статистика|аналитика|аналитические|маркетинг|маркетинговые|всегда (активны|включены)|сохранить",
    "uk": "ок|ok|гаразд|добре|зрозуміло|так|ні|ні,? дякую|закрити|продовжити( без .*)?|далі|налаштувати|налаштування( .{0,20})?|параметри|докладніше|детальніше|дізнатися більше|подробиці|тут|(лише |тільки )?(необхідні|обов'язкові)|функціональні|статистика|аналітика|аналітичні|маркетинг|маркетингові|завжди (активні|увімкнено)|зберегти",
    "el": "ok|εντάξει|κατάλαβα|κλείσιμο|συνέχεια|ναι|όχι|ρυθμίσεις|επιλογές|προσαρμογή|περισσότερ(α|ες πληροφορίες)|μάθετε περισσότερα|λεπτομέρειες|εδώ|(μόνο )?(τα )?(απαραίτητα|αναγκαία)|στατιστικά|αποθήκευση",
    "ja": "ok|利用(する|しない)|了解(しました)?|わかりました|分かりました|閉じる|はい|いいえ|続ける|設定(する|を変更|を管理|へ)?|詳細(設定|を見る|情報|はこちら)?|詳しくは?(こちら|見る)?|もっと見る|こちら|カスタマイズ|オプション|必須(のみ)?|必要(なもののみ|最小限)?|機能|統計|分析|マーケティング|広告|常に有効|保存",
    "zh": "ok|好的?|知道了|我知道了|明白了?|我明白了?|确定|確定|关闭|關閉|继续|繼續|设置|設定|設置|管理(设置|設定|偏好)?|偏好(设置|設定)?|更多(信息|资讯|資訊)?|了解更多|了解详情|了解詳情|瞭解詳情|瞭解更多|详情|詳情|查看详情|此处|此處|这里|這裡|(仅|僅|只)?(限)?必要(的)?|功能|统计|統計|分析|营销|行銷|始终启用|保存|儲存|自定义|自訂",
    "ko": "확인|알겠습니다|닫기|네|예|아니요|계속(하기)?|설정(하기| 변경| 관리)?|옵션|자세히( 보기| 알아보기)?|더 ?보기|더 알아보기|상세( ?보기)?|여기|(필수|필요한 것)만?|필수|기능|통계|분석|마케팅|광고|항상 (활성화|사용)|저장|맞춤 설정",
    "ar": "حسن[اًا]*|حسناً|فهمت|نعم|لا|لا شكرًا|إغلاق|اغلاق|متابعة|استمرار|(ال)?إعدادات( .{0,20})?|تخصيص|خيارات|إدارة (التفضيلات|الخيارات|الإعدادات)|التفضيلات|(معرفة |اعرف )?(ال)?مزيد( من المعلومات)?|اقرأ المزيد|التفاصيل|هنا|الضرورية( فقط)?|ضرورية|إحصائية|تسويقية|حفظ",
    "he": "אוקיי|הבנתי|כן|לא|לא,? תודה|סגור|סגירה|המשך|הגדרות|אפשרויות|התאמה( אישית)?|ניהול (העדפות|הגדרות)|העדפות|מידע נוסף|למידע נוסף|קרא(ו)? עוד|פרטים( נוספים)?|כאן|(רק )?(הכרחיות|חיוניות)|סטטיסטיקה|שיווק|שמירה|שמור",
}
# what a link of a notice leads to
POLICY = {
    "en": "‹(privacy|policy|policies|terms|imprint|legal notice)›",
    "de": "datenschutz|impressum|‹agb›|nutzungsbedingungen",
    "fr": "politique|confidentialité|mentions légales|conditions|vie privée|charte|données personnelles",
    "es, pt, ca": "política|privacidad|privacidade|privadesa|aviso legal|condiciones|termos|términos",
    "it": "informativa|privacy|note legali",
    "nl": "beleid|privacy|verklaring|voorwaarden",
    "sv, no, da": "policy|integritet|personvern|privatliv|erklæring|villkor|vilkår|politik",
    "fi": "seloste|käytäntö|tietosuoja|ehdot",
    "pl": "polity|prywatno|regulamin",
    "cs, sk": "zásad|soukrom|ochran|podmínk",
    "hu": "tájékoztató|adatvédel|szabályzat|irányelv",
    "ro, hr": "politic|confidențial|pravila|privatnost",
    "tr": "politika|gizlilik|aydınlatma",
    "ru, uk, bg": "политик|конфиденц|условия|політик|конфіденц|умови|поверителн",
    "el": "πολιτικ|απορρήτ|όροι",
    "ja, zh, ko": "ポリシー|プライバシー|規約|政策|隐私|隱私|声明|聲明|条款|정책|개인정보|처리방침|약관",
    "ar, fa": "سياسة|الخصوصية|الشروط",
    "he": "מדיניות|פרטיות|תנאי",
}
# what else a notice talks about, in a sentence of its own: what it is for, whose choice it is, the reader's data. A
# sentence about anything else belongs to the page. So "your visit" and "our shop" alone say nothing: a museum writes them.
TALK = {
    "en": "‹(preferences|(your|these|privacy|browser) (choices?|settings?|preferences?)|your mind|withdraw|at any time|by (continuing|clicking|browsing|using|closing|accepting|pressing|selecting|scrolling|staying)|you (agree|accept|consent|can (choose|opt))|opt.?(out|in)|(value|respect)s? your|your (privacy|choice|permission|consent|browser|experience)|privacy|before you (continue|go on)|browsing|(your|a|this) device|personal data|data protection|third.part(y|ies)|advertisers|embedded (videos?|content|media)|hosted elsewhere|social (media|sharing)|legitimate interests?|strictly (necessary|needed)|personali[sz](e|ed|es|ing|ation)|traffic|analy[sz](e|es|ing)|analytics|statistics|advert(s|ising|isements?)|relevant ads|(is that|is this|are you) (ok(ay)?|all right|alright|fine|happy)|measurement|(measure|see|learn|know|understand|count|find out) (the |our )?(audience|performance|how|which|what)|remembers? (your|you|what|how|that)|(this|our|the) (site|website|page) (is used|to (work|run|function))|(improve|enhance|optimi[sz]e).{0,40}(experience|site|website|visit|service|content)|(better|best|smooth|good).{0,20} experience|(needed|necessary|required|essential) (for|to)|always (on|active)|(these|some|others)( of them)? (help|let|allow)|(precise )?geolocation|scan device|device (characteristics|scanning)|(no|never|not)( \\p{L}+){0,3} (data|details) (is |are )?(sold|shared)|(sell|share)( \\p{L}+){0,2} (data|details))›|‹partners›.{0,60}(data|device|information)|(data|device|information).{0,60}‹partners›",
    "de": "datenschutz|jederzeit|widerruf|privatsphäre|nutzererlebnis|nutzungserlebnis|zugriffe|analys|statisti|personalisier|werbung|drittanbieter|einstellungen|(ihre|deine) (auswahl|wahl|entscheidung)|standortdaten|unter 16 jahre|erziehungsberechtigt|‹partner›.{0,60}(daten|interesse)|personalisierte anzeigen|geräteeigenschaften|endgerät|browser|weitersurfen|essenziell|(notwendig|erforderlich) (für|um)|technisch (notwendig|erforderlich)|ihre daten|personenbezogen|verarbeit|‹zwecken?›|(website|webseite|seite|angebot).{0,40}(verbesser|optimal|optimier|funktionier|betrieb|weiter)|(verbesser|optimal|optimier|funktionier|betrieb).{0,40}(website|webseite|seite|angebot)|berechtigte\\p{L}* interesse",
    "fr": "confidentialité|vie privée|(vos|votre) (choix|préférences|consentement|expérience|appareil|terminal|navigation)|à tout moment|en naviguant|navigateur|expérience (utilisateur|de navigation)|meilleure expérience|statisti|personnalis|publicit|fréquentation|mesur\\p{L}* .{0,20}(audience|performance)|partenaires.{0,60}(données|informations|stock)|données (personnelles|de navigation)|nécessaires? (au|à|pour)|bon fonctionnement|(améliorer|optimiser).{0,40}(site|service|contenu)|en (continuant|poursuivant|cliquant)|finalités|intérêt légitime|géolocalisation|caractéristiques (de l'appareil|du terminal)",
    "es, pt, ca": "privaci|privad|preferenc|preferênc|en cualquier momento|a qualquer momento|cuando quiera|quando quiser|autorizaci|autorizaç|si (sigues|seguís|continúas?|siguen) (leyendo|navegando)|(la|a|su|tu|sua) navega|navegando|navegador|(su|tu|mejor|sua|melhor) experi|experi[eê]ncia (de|do) (usuario|usuário|navega)|estad[ií]stic|estatístic|personaliz|publicid|tráfico|tráfego|analizar|analisar|analítica|terceros|terceiros|dispositivo|(datos|dados) (personales|pessoais)|(necesari|necessári)\\p{L}* (para|por)|(mejorar|melhorar).{0,40}(sitio|web|site|servicio|serviço|contenido|conteúdo)|al (continuar|hacer clic|seguir)|ao (continuar|clicar)|(su|tu|o? ?seu) (consentimiento|consentimento|elección|escolha)|finalidad|configurac|configuraç|ajustes|geolocali|localización geográfica|localização geográfica|características (del|do) dispositivo",
    "it": "preferenze|qualsiasi momento|navigando|esperienza (di navigazione|utente)|(tua|sua|vostra|migliore) (esperienza|scelta|privacy|navigazione)|statistic|personalizz|pubblicit|traffico|analizzar|terze parti|dispositivo|dati personali|necessari\\p{L}* (per|al)|(migliorare|ottimizzare).{0,40}(sito|servizi|contenut)|(continuando|proseguendo|cliccando|chiudendo)|finalità|impostazioni|revocare|geolocalizz|caratteristiche del dispositivo",
    "nl": "voorkeuren|op elk moment|altijd (wijzig|aanpass|intrek)|instellingen|(gebruikers|surf)ervaring|(uw|je) (ervaring|keuze|privacy|gegevens)|statisti|personali|advertenti|(website|site)verkeer|analyser|derden|(uw|je) apparaat|persoonsgegevens|noodzakelijk|nodig (om|voor)|(verbeter|goed).{0,40}(site|website|pagina|dienst)|(site|website|pagina).{0,40}(verbeter|goed|werk|gebruik)|door (verder|op|gebruik)|partners.{0,40}(gegevens|informatie)|(zelf|kies) .{0,20}instellen|kies .{0,20}instellen",
    "sv": "inställningar|när som helst|integritet|(användar|din )upplevelse|statisti|personalis|personligt? (anpass|innehåll)|annons|trafik|analysera|tredje ?part|din enhet|personuppgift|nödvändig|webbläsare|(förbättra|fungera).{0,40}(webbplats|sida|tjänst|innehåll|sajt)|(webbplats|sida|sajt)\\p{L}*.{0,40}(förbättra|fungera|används)|genom att (fortsätta|klicka|använda)|(ditt|dina) val|marknadsföring|samtyck",
    "no, da": "innstillinger|indstillinger|når som helst|til enhver tid|personvern|privatliv|(bruker|bruger|din |bedre )(opplevelse|oplevelse)|statisti|(tilpass|tilpas)\\p{L}* .{0,20}(innhold|indhold|annon)|annonse|annonc|trafikk?|analyse|tredjepart|(din|enheten) (enhet|enhed)|personopplysning|personoplysning|nødvendig|nettleser|browser|(forbedre|bedre|fungere|virke).{0,40}(nettsted|nettside|side|hjemmeside|tjeneste|innhold|indhold)|(nettsted|nettside|side|hjemmeside)\\p{L}*.{0,40}(forbedre|bedre|fungere|virke|brukes|bruges)|ved (å|at) (fortsette|fortsætte|klikke|bruke|bruge)|(ditt|dine|dit) valg|markedsføring|samtykke",
    "fi": "asetuk|tiedo\\p{L}*.{0,40}(siirtä|käsitel)|kumppani\\p{L}*.{0,60}tieto|milloin tahansa|yksityisy|tietosuoja|käyttökokemu|käyttäjäkokemu|tilasto|personoi|kohden|mainon|mainoks|liikennettä|analysoi|kolmansien|kolmannen|laitteel|henkilötieto|välttämättöm|selai|sivusto\\p{L}* .{0,30}(paranta|kehittä|toimi)|(paranta|kehittä).{0,40}(sivusto|palvelu)|valinta(si|nne)|suostumu|jatkamalla",
    "pl": "ustawienia|w (każdej|dowolnej) chwili|w każdym momencie|prywatnoś|doświadcze|statysty|personaliz|dopasowa|reklam|analiz|podmiot\\p{L}* trzeci|partner\\p{L}* .{0,40}dan|(twoim|państwa|swoim) urządzeni|dan\\p{L}+ osobow|niezbędn|przeglądar|(uleps|popraw|działa).{0,40}(stron|serwis|witryn|usług)|(stron|serwis|witryn)\\p{L}*.{0,40}(uleps|popraw|działa)|kontynuując|korzystając|klikając|(twój|państwa) wybór|‹cel(e|ach|ów)›|(swoje|twoje|państwa) zgod|geolokaliz|szanown\\p{L}+ użytkown|administrator\\p{L}* (twoich |pani/pana |państwa )?danych|zaufan\\p{L}* partner",
    "cs, sk": "nastaven|kdykoli|soukromí|(uživatelsk|vašeho|váš) záž|zkušenost|návštěvnost|statisti|personaliz|přizpůsob|reklam|analyz|analý|třetí\\p{L}* stran|(vaše|vašem|svém) zařízení|osobní\\p{L}* údaj|nezbytn|nutné (pro|k)|prohlížeč|prohlížením|(zlepš|vylepš|fungov).{0,40}(strán|web|služ)|(strán|web)\\p{L}*.{0,40}(zlepš|vylepš|fungov)|pokračováním|kliknutím|vaše volba",
    "hu": "beállítás|bármikor|adatvédel|felhasználói élmény|böngészési élmény|látogatottság|statiszti|személyre szab|hirdetés|reklám|forgalm|elemz|harmadik fél|eszközén|eszközödön|személyes adat|szükségesek|böngésző|böngészés|(javít|fejleszt|működ).{0,40}(oldal|webhely|szolgáltat|honlap)|(oldal|webhely|honlap)\\p{L}*.{0,40}(javít|fejleszt|működ)|folytatásával|választás(át|od)|hozzájárul",
    "ro": "setăril|oricând|experiența|statisti|personaliz|publicit|traficul|terț|dispozitiv|date\\p{L}* personale|îmbunătăț",
    "tr": "ayarlar|aydınlatma metni|istediğiniz zaman|dilediğiniz zaman|gizlili|(kullanıcı|gezinme|daha iyi bir) deneyim|deneyiminiz|istatisti|kişiselleştir|reklam|trafi|analiz|üçüncü taraf|cihazınız|kişisel veri|(gerekli|zorunlu) (olan|çerez)|tarayıcı|(site|hizmet)\\p{L}*.{0,40}(iyileştir|geliştir|çalış)|(iyileştir|geliştir).{0,40}(site|hizmet)|devam eder|tercih(iniz|leriniz)|izniniz|onayınız",
    "ru, uk, bg": "настройк|налаштуван|в любой момент|в любое время|у будь-який|будь-коли|приватн|конфиденц|(ваш|пользовательск|користувацьк)\\p{L}* (опыт|досвід)|посещаемост|відвідуваніст|статисти|персонализ|персоналіз|реклам|трафик|трафік|анализ|аналіз|третьих лиц|третіх осіб|(вашем|вашому) (устройств|пристро)|персональн|необходимы? для|необхідні? для|браузер|(улучш|покращ|работ|поліпш).{0,40}(сайт|сервис|сервіс|страниц|сторінк)|(сайт|сервис|сервіс)\\p{L}*.{0,40}(улучш|покращ|работ|працю|поліпш|пользу|корист)|продолжая|продовжуючи|(ваш|свой|свій) (выбор|вибір)",
    "el": "ρυθμίσεις|ανά πάσα στιγμή|οποιαδήποτε στιγμή|απορρήτ|απόρρητ|εμπειρία (σας|χρήστη|πλοήγησης|περιήγησης)|περιήγησ|στατιστικ|εξατομ[ιί]κ|διαφημ|επισκεψιμότητα|τρίτων|συσκευή (σας|σου)|προσωπικ(ά|ών) δεδομέν|απαραίτητ\\p{L}* για|βελτ[ιί].{0,40}(ιστ[οό]|υπηρεσ|εμπειρ)|συνεχίζοντας|επιλογ(ή|ές) σας",
    "ja, zh, ko": "設定|(ボタン|」)を押|いつでも|プライバシー|(ユーザー|閲覧|より良い|より快適な|ウェブ).{0,6}(体験|閲覧)|利便性|閲覧|統計|パーソナライズ|最適化|広告|アクセス(解析|状況|数)|分析|解析|第三者|端末|デバイス|個人(情報|データ)|ブラウザ|サービス(の)?(向上|改善)|(サイト|ページ).{0,20}(改善|向上|続け)|设置|隨時|随时|隐私|隱私|(用户|用戶|浏览|瀏覽|使用|更好的?).{0,4}(体验|體驗)|浏览|瀏覽|统计|統計|个性化|個人化|广告|廣告|流量|设备|裝置|个人(信息|数据)|個人資料|(您|你)的(选择|選擇)|설정|언제든지|개인정보|(사용자|더 나은|이용) ?경험|통계|맞춤|광고|트래픽|분석|제3자|브라우저|(사이트|서비스).{0,20}(개선|향상|이용)",
    "ar, fa": "إعدادات|في أي وقت|خصوصيت|الخصوصية|تجربتك|تجربة (المستخدم|التصفح|استخدام|أفضل)|التصفح|إحصائ|إحصاء|تخصيص|الإعلانات|إعلانات|حركة (المرور|الزيارات)|تحليل|أطراف ثالثة|جهازك|بياناتك|البيانات الشخصية|تحسين (الموقع|موقعنا|خدماتنا|أداء|تجربة)|بالمتابعة|بمتابعة|باستمرارك|اختيارات?ك|تفضيلات",
    "he": "הגדרות|בכל עת|פרטיות|חוויי?ת (ה)?(משתמש|גלישה|שימוש)|גלישה|סטטיסטי|התאמה אישית|מותאמ\\p{L}* אישית|פרסומ|תעבור|לנתח|ניתוח|צד שלישי|צדדים שלישיים|מכשיר(ך|כם)|מידע אישי|הכרחי|דפדפן|(לשפר|שיפור).{0,40}(אתר|שירות|חווי)|בחירת(ך|כם)|העדפות",
}
FOOD = (
    "‹(bak(e|es|ed|er|ery|ing)|butter|chocolate|oats?|oatmeal|dough|recipes?|flour|sugar|oven|jars?|tins?|dozen|eat|taste|delicious|crumbs?|biscuits?|vanilla|cinnamon|ginger|almonds?|nuts?|raisins?|gluten|vegan|"
    "b[aä]ck(en|t|e|er|erei)|gebacken|schoko\\p{L}*|rezepte?|zucker|mehl|lecker|teig|recettes?|beurre|farine|sucre|chocolat|four|recetas?|horno|harina|azúcar|receitas?|forno|farinha|"
    "ricett[ae]|farina|zucchero|bakken|recept(en)?|boter|bloem|suiker|bakar?|baka|smör|socker|mjöl|bager|bakt|smør|sukker|mel|leivo\\p{L}*|voi|piec\\p{L}*|masło|mąka|peč\\p{L}*|sütemény\\p{L}*|vaj)›"
    "|пек(ём|ут|арн)|пече|масл[оа]|焼き|烘焙|饼干|餅乾|굽|과자|خبز|مخبز|אפי|מאפ|φούρν|[€$£]\\s?\\d|\\d\\s?[€$£]|‹(kr|zł|kč|ft)›"
)
# a heading or a question speaks about cookies, a notice says that it uses them
ASKS = "^\\P{L}*(how|why|what|when|which|where|do|does|can i|should|is|are|wie|warum|was|welche|wozu|kann ich|darf ich|comment|pourquoi|quels?|quelles?|puis-je|cómo|por qué|para qué|qué|puedo|como|porque|come|perché|quali|posso|hoe|waarom|wat|welke|kan ik|hur|varför|vad|kan jag|hvordan|hvorfor|hva|hvad|kan jeg|miten|miksi|jak|dlaczego|czy mogę|jaké|proč|mohu|hogyan|miért|cum|nasıl|neden|как|почему|что|як|чому|що|πώς|γιατί|كيف|لماذا|ما|איך|למה|מה)(?!\\p{L})|[?？؟]\\s*$"
# but a notice may ask, too: "May we use cookies?"
MAY_WE = "‹(may|can|could) we›|‹(dürfen|können) wir›|pouvons-nous|‹podemos›|‹possiamo›|mogen (we|wij)|‹(får|kan|må) vi›|czy możemy|můžeme|voimmeko|használhatunk|можем ли|чи можемо"
# what says of a page about notices that a box on it may be an example
SHOWS = "banner|notice|popup|pop-up|dialog|consent|component|pattern|hinweis|bandeau|bannière|aviso|avviso|melding|meldung|baner|баннер|банер|バナー|横幅|배너"


def _any(words: dict[str, str]) -> str:
    return "|".join(words.values())


def _whole(pattern: str) -> str:
    return pattern.replace("‹", "(?<![\\p{L}\\p{N}])").replace("›", "(?![\\p{L}\\p{N}])")


def words() -> dict[str, str]:
    """What ``NOTICE_JS`` is called with."""
    rows = {
        "cookie": _any(COOKIE), "use": _any(USE), "answer": _any(ANSWER), "consent": CONSENT, "track": TRACK,
        "policy": _any(POLICY), "talk": _any(TALK), "food": FOOD, "asks": ASKS, "may_we": MAY_WE, "shows": SHOWS,
    }  # fmt: skip
    return {**{k: _whole(v) for k, v in rows.items()}, "short": f"^[^\\p{{L}}]*({_any(SHORT)})[^\\p{{L}}]*$"}


# Called with ``words()``. Takes the notices off the page and an empty layer over it with them: ``{gone, left}``.
NOTICE_JS = r"""
rows => {
  const say = Object.fromEntries(Object.entries(rows).map(([k, v]) => [k, new RegExp(v, 'iu')]));
  const all = [...document.body.querySelectorAll('*')].slice(0, 60000);
  const style = e => getComputedStyle(e);
  const shown = e => e.checkVisibility({visibilityProperty: true, opacityProperty: true});
  const size = e => e.getBoundingClientRect();
  const seen = e => { const r = size(e); return shown(e) && r.width > 1 && r.height > 1; };
  const large = e => { const r = size(e); return r.width > 120 && r.height > 80; };
  const letters = t => /\p{L}{2}|\p{Script=Han}|\p{Script=Hangul}/u.test(t);
  const press = 'button, summary, [role=button], input[type=submit], input[type=button], input[type=reset], input[type=image]';
  const label = e => (e.innerText || e.value || e.getAttribute('aria-label') || e.title || e.getAttribute('alt')
    || e.querySelector('img[alt]')?.alt || e.querySelector('svg title')?.textContent || '').trim();

  // ---- what a text says
  const brief = t => !letters(t) || say.short.test(t) || say.answer.test(t) || say.cookie.test(t);
  // "Okay, got it", "Marketing (4)": each part of it for itself
  const short = t => t.length < 60 && !say.food.test(t) && (brief(t) || t.replace(/\([^)]*\)/g, ' ').split(/[,;/\n]|\s(?:and|&|und|et|y|e|en|och|og|ja|i|a|ve|и|та|и)\s/iu).every(x => brief(x.trim())));
  // consent alone is no cookie notice: a study, a boat trip and a form for parents ask for it too
  const partners = t => /partner/i.test(t) && /(stor|access|information)[^.]{0,80}device/i.test(t);
  // a notice speaks for the site that uses the cookies: "we use", "this site uses", not "the server sets"
  const ours = /\b(we|our|us|you|your|this|site|website|page|service|uses)\b/i, latin = /\b(use|uses|using|used|set|sets|place|places|store|stores|need|needs|run|runs|rely|relies|work|works)\b/i;
  // and it uses the cookies: "we use only real vanilla in our cookies" does not
  const those = new RegExp(`${latin.source}( on| with)?\\W+(\\w+\\W+){0,3}cookies?\\b|\\bcookies?\\W+(\\w+\\W+){0,4}(used|set|stored|placed|needed)\\b|(technolog|files)\\w*\\W.*cookies?`, 'i');
  // it says that cookies are used: ``rest`` is the sentence without its links, "How we use cookies" is a heading
  const states = (t, rest = t) => (!say.asks.test(t.trim()) || say.may_we.test(t)) && !say.food.test(t) && (say.cookie.test(t)
    ? (say.use.test(rest) || say.answer.test(rest) || say.talk.test(rest)) && (!latin.test(rest) || (ours.test(rest) && (those.test(t) || say.answer.test(rest) || say.talk.test(rest))))
    : (say.consent.test(t) && say.track.test(t)) || partners(t));
  const known = t => !letters(t) || (!say.food.test(t) && (say.cookie.test(t) || say.consent.test(t) || say.talk.test(t))) || short(t);
  const sentences = t => {
    const out = [], ends = /[.!?…]+["'”’»)\]]*(?=\s|$)|[。！？؟।]|[\n•|]/gu;
    const text = t.replace(/\b(e\.\s?g|i\.\s?e|z\.\s?B|d\.\s?h|u\.\s?a|p\.\s?ex|o\.\s?a|bl\.\s?a|m\.\s?m|t\.\s?ex|f\.\s?eks|np|tzv|ggf|bzw|incl|inkl|etc|No)\./gi, x => x.replace(/\./g, '_'));
    let from = 0;
    for (const m of text.matchAll(ends)) { out.push([from, m.index + m[0].length]); from = m.index + m[0].length; }
    return [...out, [from, t.length]].filter(([a, b]) => t.slice(a, b).trim());
  };

  // a link that closes a notice, as its button would; "Read more" does not
  const closes = /^[^\p{L}]*(ok(ay|é|ej|ei)?|x|got it|close|dismiss|verstanden|schließen|(j'ai )?compris|fermer|entendido|vale|cerrar|(ho )?capito|chiudi|entendi|percebi|fechar|begrepen|sluiten|stäng|jag förstår|lukk?|forstått|forstået|selvä|sulje|rozumiem|zamknij|rozumím|zavřít|rendben|értem|bezár|tamam|anladım|kapat|понятно|хорошо|закрыть|зрозуміло|закрити|εντάξει|κλείσιμο|了解|閉じる|知道了|我知道了|关闭|關閉|확인|닫기|إغلاق|הבנתי|סגור)[^\p{L}]*$/iu;

  // ---- what a box holds: null when anything in it is not the notice's own, else {states, answers, links, size}
  const other = 'main, article, nav, video, audio, iframe, object, embed, canvas, textarea, select, [contenteditable]';
  const read = (box, foot) => {
    const got = {states: false, answers: false, links: false, agrees: false, picks: 0, size: 0};
    let runs = [], fine = true;
    const leads = a => { const t = label(a), to = a.getAttribute('href') || ''; return t ? short(t) || (t.length < 80 && say.policy.test(t)) || /cookie|consent|privacy|datenschutz/i.test(to) : !to || to[0] === '#'; };
    const flush = quiet => {
      const now = runs; runs = [];
      const text = now.map(r => r.text).join('');
      got.size += text.trim().length;
      if (!letters(text) || !fine) return;
      let at = 0;
      for (const r of now) { r.a = at; at += r.text.length; r.b = at; }
      for (const [a, b] of sentences(text)) {
        const parts = now.filter(r => r.a < b && r.b > a).map(r => ({...r, text: text.slice(Math.max(a, r.a), Math.min(b, r.b))}));
        const said = text.slice(a, b), rest = parts.filter(r => !r.link).map(r => r.text).join(' ');
        const links = parts.filter(r => r.link && letters(r.text));
        if (!letters(rest)) {  // links in a row: each for itself. In the foot of a page they may be the page's own
          if (!links.every(r => leads(r.link)) || (foot && links.some(r => !short(r.text)))) return void (fine = false);
          continue;
        }
        const words = parts.filter(r => letters(r.text));
        if (!known(said) && !words.every(r => known(r.text.trim()))) return void (fine = false);
        // a name beside the sentence is not a part of it: "Harbour Boots" "We use cookies", "We use cookies" "Cart 0"
        const first = words[0], next = words[1], last = words.at(-1), before = words.at(-2);
        const big = r => /^[^\p{L}]*\p{Lu}/u.test(r.text), alone = r => r.inside && !known(r.text.trim());
        if (words.length > 1 && ((alone(first) && big(next)) || (alone(last) && !/[,;:]\s*$/.test(before.text)))) return void (fine = false);
        for (const r of links) {
          const k = parts.indexOf(r), middle = letters(parts.slice(0, k).map(x => x.text).join('')) && /\S/.test(parts.slice(k + 1).map(x => x.text).join(''));
          if (!middle && !leads(r.link)) return void (fine = false);
        }
        if (!quiet && states(said, rest)) { got.states = true; got.agrees ||= say.answer.test(rest) || say.talk.test(rest.split(/[,;]/)[0]); }
      }
    };
    const walk = (n, link, inside, quiet) => {
      if (!fine || got.size > 4000) return void (fine = false);
      if (n.nodeType === 3) return void runs.push({text: n.nodeValue.replace(/\s+/g, ' '), link, inside});
      if (n.nodeType !== 1 || ['SCRIPT', 'STYLE', 'TEMPLATE', 'LINK', 'META'].includes(n.tagName)) return;
      if (n.tagName === 'BR') return void runs.push({text: '\n', link: null, inside: null});
      const s = style(n), flat = s.display === 'contents';
      if (!flat && !shown(n)) return;
      const r = size(n);
      // for the ears only, or folded away: nobody sees it
      if (!flat && (r.width <= 2 || r.height <= 2) && s.overflow !== 'visible' && s.display !== 'inline') return;
      if (n.shadowRoot || n.matches(other) || (s.backgroundImage.includes('url(') && large(n))) return void (fine = false);
      for (const p of ['::before', '::after']) {
        const c = getComputedStyle(n, p).content.match(/^"(.*)"$/)?.[1];
        if (c && letters(c) && !known(c)) return void (fine = false);
      }
      const tag = n.tagName.toUpperCase();
      if (n.matches(press)) {
        const t = label(n);
        got.size += t.length;
        if (n.querySelector('a') || !short(t)) return void (fine = false);
        if (tag !== 'SUMMARY') { got.answers = true; got.picks += say.answer.test(t); }
        flush(quiet);
        return;
      }
      if (tag === 'INPUT') return void (['hidden', 'checkbox', 'radio'].includes(n.type) || (fine = false));
      if (tag === 'IMG' || tag === 'SVG') {
        const t = tag === 'IMG' ? n.alt : n.textContent.trim() || n.getAttribute('aria-label') || '';
        if (large(n) || (!link && !known(t))) fine = false;
        return;
      }
      if (tag === 'A') {
        link = n;
        if (!letters(n.innerText || '') && !leads(n)) return void (fine = false);
        const t = (n.innerText || '').trim(), to = n.getAttribute('href') || '#';
        if (t && t.length < 60 && (say.answer.test(t) || (to[0] === '#' && closes.test(t)))) { got.links = true; got.picks += say.answer.test(t); }
      }
      const block = !flat && !s.display.startsWith('inline') || tag === 'LABEL';
      quiet ||= /^(H[1-6]|LI|DT|LEGEND|FIGCAPTION)$/.test(tag);
      if (block) flush(quiet);
      for (const c of n.childNodes) walk(c, link, block || flat ? null : inside || (tag === 'A' ? null : n), quiet);
      if (block) flush(quiet);
    };
    walk(box, null, null, false);
    flush(false);
    return fine && got.size <= 4000 ? got : null;
  };

  // ---- where a box stands
  // fixed to a part of the page that is drawn smaller or turned, a box is an example in it, not a layer over the page
  const held = e => { for (let p = e.parentElement; p && p !== document.documentElement; p = p.parentElement) { const s = style(p); if ([s.transform, s.filter, s.perspective, s.backdropFilter].some(v => v && v !== 'none') || /paint|layout|strict|content/.test(s.contain)) return true; } return false; };
  const talks = 'dialog, [role=dialog], [role=alertdialog], [aria-modal=true]';
  const over = e => { const p = style(e).position; return (p === 'fixed' || (p === 'absolute' && e.matches(talks))) && !held(e); };
  const edge = e => style(e).position === 'sticky';
  const foot = 'header, footer, [role=banner], [role=contentinfo]';
  const text = 'main, article, [role=main], [role=article], details, table, blockquote, figure, pre, li, dl';
  // "has-cookie-banner" on a page says that there is one, not that this is it
  const names = e => [e.tagName.includes('-') ? e.tagName : '', e.id, e.getAttribute('class') || '', e.getAttribute('aria-label') || ''].join(' ').replace(/([a-z])([A-Z])/g, '$1-$2').replace(/(^|\s)(has|with|show|no|is)-\S+/gi, ' ');
  const named = e => /cookie|consent|gdpr|cmp-|privacy-(banner|notice)/i.test(names(e));
  const what = 'cookies?|ev[aä]ste(et)?|kakor|[cç]erez|ciastecz(ka|ek)|consent|gdpr|cmp|privacy', kind = 'banner|bar|notice|notification|popup|pop-up|modal|overlay|layer|message|wall|dialog|strip|alert|panel|prompt|manager|hinweis|leiste|meldung|aviso|avviso|bandeau|melding|ilmoitus|baner|lista|liste|info|uyar[iı]';
  const calls = new RegExp(`(${what})[-_ ]?((consent|choices?|law|policy)[-_ ]?)?(${kind})(?![a-z])|(${kind})[-_ ]?(${what})(?![a-z])`, 'i');
  const called = e => calls.test(names(e)) || e.matches(talks);
  const heads = [...document.querySelectorAll('h1, h2, h3, h4, h5, h6, legend, figcaption')].filter(shown);
  const about = t => say.cookie.test(t) || say.consent.test(t) || /privacy|datenschutz/i.test(t);
  // a heading about cookies stands over all that is in the same part of the page
  const under = e => about(document.title) || heads.some(h => {
    if (e.contains(h) || !about(h.innerText || '')) return false;
    let p = h.parentElement;
    while (p && p !== document.body && (p.matches('header, hgroup') || (p.innerText || '').trim() === (h.innerText || '').trim())) p = p.parentElement;
    return p && p.contains(e) && !(p !== document.body && over(p));
  });
  const shows = [document.title, ...heads.filter(h => h.tagName === 'H1').map(h => h.innerText || '')].some(t => about(t) && say.shows.test(t));
  const up = (e, is) => { for (let p = e.parentElement; p && p !== document.body; p = p.parentElement) if (is(p)) return p; return null; };
  // the page's own text, in the order it is read, without its head and foot and what lies over it
  let prose = null;
  const around = e => {
    if (!prose) {
      prose = [];
      const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT), out = new Map();
      const away = p => { if (!p || p === document.body) return false; if (!out.has(p)) out.set(p, p.matches('header, footer, nav, script, style, template, noscript') || over(p) || away(p.parentElement)); return out.get(p); };
      for (let n; (n = walk.nextNode());) {
        const p = n.parentElement;
        if ((n.nodeValue.trim().length > 25 || (letters(n.nodeValue) && p.closest('h1, h2, h3'))) && !away(p) && shown(p)) prose.push(n);
      }
    }
    const rest = prose.filter(n => !e.contains(n));
    return rest.some(n => e.compareDocumentPosition(n) & 2) && rest.some(n => e.compareDocumentPosition(n) & 4);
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
  const picture = e => [...document.querySelectorAll('img, video, svg, canvas')].some(p => !e.contains(p) && !p.closest('header, footer, nav') && large(p));
  const tops = heads.filter(h => h.tagName === 'H1');
  const top = tops.length ? tops : heads.filter(h => /^H[23]$/.test(h.tagName)).slice(0, 1);
  const kept = new Map();
  // a box that may be the page itself: with its main heading, with most of its text, or with nothing else beside it
  const page = e => {
    if (kept.has(e)) return kept.get(e);
    const heading = top.find(h => e.contains(h)), rest = beside(e), much = (e.innerText || '').trim().length;
    // a heading in a box over the page is the notice's own, unless it is what a page about cookies is called
    const mine = heading && !top.some(h => !e.contains(h)) && (!over(e) || (heading.tagName === 'H1'
      && /policy|statement|how we use|richtlinie|erklärung|politique|política|informativa|beleid|erklæring|polityka|ポリシー|政策/i.test(heading.innerText || '')));
    const is = !!mine || (much > 600 && much > rest) || (!rest && !picture(e));
    kept.set(e, is);
    return is;
  };

  const at_rest = (box, e) => !page(box) && [...box.querySelectorAll(`a, ${press}`)].some(b => !e.contains(b) && seen(b) && say.answer.test(label(b)));
  const stands = (e, got) => {
    const flow = () => (called(e) || named(e) || got.picks > 1 || up(e, p => p.matches(foot))) && (got.answers || got.links) && !up(e, p => p.matches(text)) && !e.matches(text) && !under(e) && !around(e);
    if (over(e)) return !shows && (!up(e, p => p.matches(text)) || !under(e));
    const box = up(e, p => over(p) || edge(p));
    if (edge(e) || (box && !over(box))) {
      const at = edge(e) ? e : box;
      if (at !== e && at_rest(at, e)) return false;
      return !up(at, p => p.matches(text)) && !up(e, p => p !== at && at.contains(p) && p.matches(text)) && !at.matches(text) && !under(e) && (at === e || !page(at) || flow());
    }
    // the words of a notice without its buttons are no notice: the rest of it would stand there, cut in two
    if (box && at_rest(box, e)) return false;
    if (!box) return flow();
    if (page(box)) return flow();  // the whole page stands in a box: this one is in its flow
    return !shows && !up(e, p => p.matches(text) && box.contains(p)) && (!up(box, p => p.matches(text)) || !under(e));
  };
  const only = e => {
    if (!shown(e) || e.matches('body, h1, ' + text.split(', ').slice(0, 4).join(', '))) return false;
    const got = read(e, e.matches(foot) && !up(e, over));
    if (!got || !got.states) return false;
    // over the page a notice may have no button at all; at an edge it has one, or says how to agree
    const box = over(e) || (up(e, over) && got.links), side = (edge(e) || up(e, edge)) && (got.links || got.agrees);
    return !!(got.answers || got.links || box || side) && !page(e) && stands(e, got);
  };

  // ---- the boxes around every word about cookies, the outermost first
  const near = new Set();
  const walk = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n; (n = walk.nextNode());) {
    if (!say.cookie.test(n.nodeValue) && !say.consent.test(n.nodeValue) && !/partner/i.test(n.nodeValue)) continue;
    for (let p = n.parentElement; p && p !== document.body && !near.has(p); p = p.parentElement) near.add(p);
  }
  const order = all.filter(e => near.has(e)), go = [];
  for (const e of order) if (!go.some(g => g.contains(e)) && only(e)) go.push(e);
  for (const e of go) e.style.setProperty('display', 'none', 'important');
  if (go.length) {
    // an empty layer over the words goes with the notice; one behind them is the ground of the page
    const words = [];
    const lines = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT), range = document.createRange();
    for (let n; words.length < 40 && (n = lines.nextNode());) {
      if (!letters(n.nodeValue) || !shown(n.parentElement)) continue;
      range.selectNodeContents(n);
      const r = range.getClientRects()[0];
      if (r && r.width > 1 && r.top >= 0 && r.bottom <= innerHeight && r.left >= 0 && r.right <= innerWidth) words.push([n.parentElement, r.left + r.width / 2, r.top + r.height / 2]);
    }
    const layers = all.filter(e => {
      if (!shown(e) || style(e).position !== 'fixed' || (e.innerText || '').trim() || e.shadowRoot || e.querySelector('img, video, svg, canvas, iframe, input')) return false;
      const r = size(e);
      return r.width >= innerWidth * 0.95 && r.height >= innerHeight * 0.95 && ![e, ...e.querySelectorAll('*')].some(x => style(x).backgroundImage.includes('url('));
    });
    for (const e of layers) e.style.setProperty('pointer-events', 'auto', 'important');
    const covers = layers.filter(e => words.some(([w, x, y]) => {
      const pile = document.elementsFromPoint(x, y), at = pile.indexOf(e), under = pile.findIndex(p => p === w || w.contains(p) || p.contains(w));
      return at >= 0 && pile.slice(at + 1).some(p => p === w) && under >= 0;
    }));
    for (const e of covers) e.style.setProperty('display', 'none', 'important');
    for (const e of [document.documentElement, document.body]) e.style.setProperty('overflow', 'visible', 'important');
  }

  // ---- what is left and may be one, in any language: a box over the page, at an edge or named like it that says it uses
  // cookies, or that speaks of them or of privacy with something to press; a box in the page that would be one but for its
  // place or its other words; a frame; a part of the page that nobody can read
  const privacy = new RegExp(`privacy|datenschutz|privacidad|privacidade|confidentialité|personvern|prywatno|integritet|プライバシー|隐私|隱私|개인정보|конфиденц|information on (your|a) device`, 'iu');
  const word = new RegExp(`${rows.cookie}|${rows.consent}|${privacy.source}`, 'iu');
  const roots = all.filter(e => e.shadowRoot && shown(e));
  const inner = r => [...r.shadowRoot.childNodes].filter(c => !['STYLE', 'SCRIPT'].includes(c.nodeName)).map(c => c.textContent).join('\n');
  const says = e => {  // without the links: a menu may name cookies
    let out = '';
    const lines = document.createTreeWalker(e, NodeFilter.SHOW_TEXT);
    for (let n; (n = lines.nextNode());) if (shown(n.parentElement) && !n.parentElement.closest('a:not([role=button]), h1, h2, h3, script, style, template')) out += n.nodeValue + ' ';
    return out;
  };
  const uses = t => sentences(t).some(([a, b]) => states(t.slice(a, b)));
  const tap = `${press}, a, label, [onclick], [class*=btn], [class*=button]`;
  const left = all.some(e => {
    if (!shown(e) || e.matches('body, main')) return false;
    const box = size(e), placed = over(e) || edge(e) || named(e);
    if (e.tagName === 'IFRAME') return /cookie|consent|gdpr|cmp-|privacy-(banner|notice)/i.test([e.id, e.className, e.title, e.name, e.src].join(' ')) && box.height > 40;
    // a closed part of the page that nobody can read: said when it is called so, or is a component over the page
    if (!e.shadowRoot && !e.childNodes.length && box.width > 100 && box.height > 30 && (named(e) || (over(e) && e.tagName.includes('-')))) return true;
    const inside = roots.filter(r => e.contains(r));
    // a paragraph that is one, in the middle of another text and with nothing to press
    if (!placed && !inside.length && near.has(e) && !e.closest('footer') && !e.matches(text) && !up(e, p => p.matches('li, figure, pre, blockquote')) && !under(e) && (read(e)?.states || sentences(e.innerText || '').some(([a, b]) => { const t = e.innerText.slice(a, b); return states(t) && (say.answer.test(t) || say.talk.test(t.split(/[,;]/).at(-1))); }))) return true;
    if (!placed && !inside.length && !(near.has(e) && e.querySelector(`a, ${press}`))) return false;
    if (e.querySelector('main') || (e.matches('article') && !placed)) return false;
    const whole = [e.innerText || '', ...inside.map(inner)].join('\n').trim();
    if (whole.length > 20000 || !word.test(whole)) return false;
    const lines = uses(e.innerText || '') || inside.some(r => uses(inner(r)));
    if (whole.length < 4000 && lines && [...e.querySelectorAll(`a, ${press}`)].some(b => seen(b) && letters(label(b)) && (b.tagName === 'A' ? say.answer.test(label(b)) && label(b).length < 40 : short(label(b))))) return true;
    if (!placed && !inside.includes(e)) return false;
    if (!over(e) && !edge(e) && e.closest('footer')) return false;
    if (lines) return true;
    const taps = [...e.querySelectorAll(tap), ...inside.flatMap(r => [...r.shadowRoot.querySelectorAll(tap)])].filter(seen);
    const prose = [says(e), ...inside.map(inner)].join('\n');
    // of cookies with anything to press; of privacy only with an answer to give: a contents list names it, too
    const named_ = sentences(prose).map(([a, b]) => prose.slice(a, b)).some(t => say.cookie.test(t) && !say.food.test(t) && !say.asks.test(t.trim()));
    if (over(e) && named_) return true;
    return whole.length > 40 && taps.length > 0 && (named_ || (privacy.test(prose) && taps.some(t => say.answer.test(label(t)) && (over(e) || t.matches(press)))));
  });
  return {gone: go.length, left};
}
"""
