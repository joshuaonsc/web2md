"""What error, block, check and consent pages say, one entry for each language.

Data only, for article2md_extract.py, which holds the English wording and the
rules. Everything is compared after _folded() there: case, accents, full-width
forms and invisible marks make no difference, and a space beside a Chinese or
Japanese character is dropped. So write a phrase as the page spells it, but
leave such a space out.

How to write an entry:

- The fields that hold titles are patterns for the whole of a title, or for the
  part of it beside the site's name. Use only (?:a|b), ?, and [^|]{1,40}? for the
  name of a site. A pattern must not match a headline that goes on.
- The fields that hold text are phrases looked for anywhere in it. A bar parts
  forms of one phrase that count once together, since some rules ask for two
  different phrases. A phrase should be one that only such a page says to its
  visitor, and never the plain title ("page not found"), which every story
  about error pages quotes. One phrase is enough under an error page's title,
  and a story about a closed road can stand under "access denied". So let each
  phrase of an error page name the page, the article, the address or the link:
  "you have no permission" is what a guard says, too.
"""

from typing import NamedTuple, Tuple


class Wording(NamedTuple):
    """How such pages speak in one language."""

    # The word for an error, as it stands beside a status number: "Fehler 404".
    fault: str
    # How a title apologises before it says what is wrong: "Hoppla! Seite ...".
    sorry: str = ""
    # What an error page calls itself in its title, and what it tells its visitor.
    error_titles: Tuple[str, ...] = ()
    error_text: Tuple[str, ...] = ()
    # The same for a page that asks for consent to cookies.
    consent_titles: Tuple[str, ...] = ()
    consent_text: Tuple[str, ...] = ()
    # Cloudflare's check page: its title without the three dots, and what it says.
    waiting: str = ""
    check_text: Tuple[str, ...] = ()
    # A page saying the visitor was blocked, Cloudflare's or a firewall's.
    block_text: Tuple[str, ...] = ()
    # How a byline opens: a word like "by", or a label like "Author:".
    by: str = ""
    author: str = ""
    # The months as a date prints them, long and short.
    months: str = ""


GERMAN = Wording(
    fault="fehler|http-fehler|fehlercode|http-status",
    sorry="entschuldigung|verzeihung|hoppla|huch|ups|(?:es )?tut uns leid",
    error_titles=(
        r"(?:(?:die|diese|ihre) )?(?:(?:angeforderte|angegebene|aufgerufene|gesuchte|gewünschte) )?"
        r"seite (?:(?:wurde|konnte) )?(?:leider )?nicht gefunden(?: werden)?",
        r"(?:(?:die|diese) )?(?:(?:angeforderte|gesuchte|gewünschte) )?seite (?:ist )?(?:leider )?"
        r"(?:(?:derzeit|momentan|zurzeit) )?nicht (?:mehr )?(?:erreichbar|verfügbar|vorhanden)",
        r"(?:(?:die|diese) )?(?:(?:angeforderte|gesuchte|gewünschte) )?seite existiert "
        r"(?:leider )?nicht(?: mehr)?",
        r"(?:(?:der|dieser) )?(?:(?:angeforderte|gesuchte|gewünschte) )?artikel "
        r"(?:(?:wurde|konnte) )?(?:leider )?nicht gefunden(?: werden)?",
        r"(?:(?:der|dieser) )?artikel (?:ist )?(?:leider )?nicht (?:mehr )?verfügbar",
        r"(?:(?:beitrag|datei|dokument|inhalt|ressource|url) )?nicht gefunden",
        r"datei oder verzeichnis (?:wurde )?nicht gefunden",
        r"(?:der )?zu(?:griff|gang) (?:wurde )?(?:verweigert|verboten|nicht (?:erlaubt|gestattet))",
        r"(?:interner )?server-?fehler", r"fehlerseite", r"fehler",
        r"(?:(?:der|die|diese) )?(?:dienst|server|service|webseite|website) (?:ist )?"
        r"(?:(?:derzeit|vorübergehend|zurzeit) )?nicht (?:erreichbar|verfügbar)",
        r"(?:es ist )?(?:ein )?fehler (?:ist )?aufgetreten",
        r"zu viele anfragen", r"ungültige anfrage",
    ),
    error_text=(
        "seite, die sie suchen|seite, die du suchst|seite, die sie aufrufen"
        "|seite, die du aufrufen",
        "angeforderte seite|gesuchte seite|gewünschte seite|aufgerufene seite",
        "angeforderte url|angeforderte ressource",
        "von ihnen gesuchte artikel|von ihnen gesuchten artikel|artikel, den sie suchen"
        "|artikel, den du suchst",
        "seite wurde nicht gefunden|seite konnte nicht gefunden"
        "|seite konnte leider nicht gefunden",
        "seite existiert nicht|seite existiert leider nicht|diese seite gibt es nicht",
        "seite ist nicht mehr verfügbar|seite ist leider nicht mehr verfügbar",
        "keine berechtigung, um auf dies|keine berechtigung, auf dies"
        "|keine berechtigung, diese seite|keine berechtigung für diese seite"
        "|nicht berechtigt, auf dies|nicht berechtigt, diese seite",
        "wir die seite nicht finden|wir diese seite nicht finden",
        "link, dem sie gefolgt sind|link, dem du gefolgt bist",
        "seite wurde möglicherweise|seite wurde vermutlich",
    ),
    consent_titles=(
        r"bevor (?:sie fortfahren|du fortfährst|sie weiterlesen|du weiterliest)",
        r"bevor (?:sie|du) zu [^|]{1,40}? weiterge(?:hen|hst)",
        r"wir (?:achten|respektieren|schätzen) (?:ihre|deine) privatsphäre",
        r"(?:ihre|deine) privatsphäre ist uns wichtig|(?:ihr|dein) datenschutz ist uns wichtig",
        r"(?:consent|cookie|datenschutz|einwilligungs|privatsphäre)[- ]?"
        r"(?:auswahl|einstellungen|einwilligung|optionen|präferenzen|zustimmung)",
    ),
    consent_text=(
        "unsere partner|unseren partnern|unserer partner",
        "wir verwenden cookies|verwenden wir cookies|wir nutzen cookies|nutzen wir cookies",
        "cookies und daten|cookies und ähnliche|cookies und andere|wie cookies",
        "alle akzeptieren|alles akzeptieren|alle cookies akzeptieren",
        "alle ablehnen|alles ablehnen|alle cookies ablehnen",
        "personalisierte werbung|personalisierter werbung|personalisierte anzeigen",
        "informationen auf einem gerät|informationen auf ihrem gerät"
        "|informationen auf einem endgerät",
        "berechtigtes interesse|berechtigten interesses|berechtigte interessen",
        "ihre einwilligung|deine einwilligung|ihre zustimmung|deine zustimmung"
        "|einwilligung widerrufen",
        "genaue standortdaten",
    ),
    waiting="nur einen moment",
    check_text=(
        "bestätigen sie, dass sie ein mensch sind",
        "überprüfen, ob sie ein mensch sind|überprüft, ob sie ein mensch sind"
        "|überprüfung, ob sie ein mensch sind",
        "muss die sicherheit ihrer verbindung",
        "javascript und cookies, um fortzufahren"
        "|javascript und cookies aktivieren, um fortzufahren",
    ),
    block_text=(
        "sie wurden blockiert|sie wurden leider blockiert"
        "|warum wurde ich blockiert|warum wurde ich gesperrt",
        "ihr zugriff wurde blockiert|ihr zugriff wurde gesperrt",
        "ihre ip-adresse wurde blockiert|ihre ip-adresse wurde gesperrt"
        "|ihre ip-adresse ist gesperrt",
    ),
    by="von",
    author="autor|autorin|autoren|text|text von|geschrieben von",
    months="januar jänner februar märz april mai juni juli august september oktober november "
           "dezember jan feb mär mrz apr jun jul aug sep sept okt nov dez",
)

FRENCH = Wording(
    fault="erreur|erreur http|code d'erreur|état http",
    sorry="(?:nous sommes )?désolée?s?|oups|pardon",
    error_titles=(
        r"(?:(?:la|cette|votre) )?page (?:web )?(?:(?:demandée|recherchée) )?"
        r"(?:que vous (?:cherchez|demandez|recherchez) )?"
        r"(?:(?:(?:est|semble) )?(?:introuvable|inexistante|indisponible|non disponible)"
        r"|n'a pas (?:été|pu être) trouvée|non trouvée"
        r"|n'existe (?:pas|plus)|n'est (?:pas|plus) disponible)",
        r"(?:l'|cet )?article (?:(?:est )?introuvable|non trouvé|n'existe (?:pas|plus)"
        r"|n'est plus disponible)",
        r"(?:(?:contenu|document|fichier|ressource|url|fichier ou répertoire) )?"
        r"(?:introuvable|non trouvée?)",
        r"(?:l')?accès (?:(?:est|a été) )?(?:refusé|interdit|non autorisé)",
        r"erreur (?:interne )?(?:(?:du|de) )?serveur(?: interne)?", r"erreur interne",
        r"(?:(?:le|ce) )?(?:serveur|service|site) (?:est )?"
        r"(?:(?:momentanément|temporairement) )?indisponible",
        r"page d'erreur", r"une erreur (?:est survenue|s'est produite)", r"erreur",
        r"trop de requêtes", r"(?:mauvaise requête|requête (?:incorrecte|invalide))",
    ),
    error_text=(
        "page que vous recherchez|page que vous cherchez|page que vous demandez"
        "|page que vous avez demandée",
        "page demandée|page recherchée",
        "url demandée|ressource demandée",
        "page n'existe pas|page n'existe plus",
        "page est introuvable|page semble introuvable|page n'a pas été trouvée"
        "|page n'a pas pu être trouvée",
        "article que vous recherchez|article que vous cherchez|article que vous avez demandé",
        "rien n'ait été trouvé à cet",
        "permission d'accéder à cette page|autorisation d'accéder à cette page"
        "|droits pour accéder à cette page|autorisé à accéder à cette page"
        "|autorisé à voir cette page",
        "ne trouvons pas la page|n'avons pas trouvé la page|impossible de trouver la page",
        "lien que vous avez suivi",
        "page a peut-être été",
    ),
    consent_titles=(
        r"avant (?:d'accéder|de continuer|de poursuivre)(?: (?:à|au|sur|vers) [^|]{1,40}?)?",
        r"nous (?:respectons|accordons de l'importance à|attachons de l'importance à) "
        r"votre vie privée",
        r"(?:le )?respect de votre vie privée(?: est (?:notre|une) priorité)?",
        r"votre vie privée (?:nous importe|nous tient à cœur|est importante?(?: pour nous)?"
        r"|est notre priorité)",
        r"(?:choix|gérer|gestion|paramètres|paramétrage|préférences) "
        r"(?:(?:de|des|les|mes|vos) )?(?:confidentialité|consentement|cookies)",
    ),
    consent_text=(
        "nos partenaires",
        "nous utilisons des cookies|utilisons des cookies",
        "cookies et d'autres données|cookies et des données|cookies et autres"
        "|tels que les cookies|tels que des cookies|comme les cookies|cookies ou technologies",
        "tout accepter|accepter tout|accepter tous|accepter et fermer",
        "tout refuser|refuser tout|continuer sans accepter",
        "publicités personnalisées|publicité personnalisée|annonces personnalisées",
        "informations sur un appareil|informations sur votre appareil"
        "|informations sur un terminal|informations sur votre terminal",
        "intérêt légitime|intérêts légitimes",
        "votre consentement",
        "géolocalisation précise",
    ),
    waiting="un instant",
    check_text=(
        "vérifiez que vous êtes humain|vérifiez que vous êtes un humain"
        "|vérifiez que vous êtes un être humain|confirmez que vous êtes humain",
        "vérification que vous êtes humain|vérification que vous êtes un être humain",
        "doit vérifier la sécurité de votre connexion",
        "javascript et les cookies pour continuer",
    ),
    block_text=(
        "vous avez été bloqué|pourquoi ai-je été bloqué",
        "votre accès a été bloqué",
        "votre adresse ip a été bloquée|votre adresse ip est bloquée"
        "|votre adresse ip a été bannie",
    ),
    by="par|propos recueillis par",
    author="auteur|auteure|auteurs|autrice|texte|rédaction",
    months="janvier février mars avril mai juin juillet août septembre octobre novembre décembre "
           "janv févr avr juil sept oct nov déc",
)

SPANISH = Wording(
    fault="error|error http|código de error|estado http",
    sorry="lo sentimos|disculpe|disculpa|perdón|ups|uy|vaya",
    error_titles=(
        r"(?:(?:la|esta) )?página (?:web )?(?:(?:buscada|solicitada|que buscas?) )?"
        r"(?:no (?:(?:fue|ha sido|pudo ser) )?encontrada|no (?:está )?disponible"
        r"|(?:ya )?no existe|ya no está disponible|inexistente)",
        r"no (?:se (?:encontró|encuentra|ha encontrado|ha podido encontrar|puede encontrar"
        r"|pudo encontrar)|encontramos|hemos encontrado|podemos encontrar) "
        r"(?:(?:la|esa|esta) )?página",
        r"(?:(?:el|este) )?artículo (?:no (?:encontrado|disponible|existe)|ya no está disponible)",
        r"(?:(?:archivo|contenido|documento|noticia|recurso|url) )?no encontrad[oa]",
        r"no se encuentra el archivo o directorio",
        r"(?:el )?acceso (?:(?:está|fue|ha sido) )?(?:denegado|prohibido|no autorizado)",
        r"error (?:interno )?(?:de|del) servidor(?: interno)?", r"error interno",
        r"(?:(?:el|este) )?(?:servicio|servidor|sitio|sitio web) (?:está )?"
        r"(?:temporalmente )?no disponible(?: temporalmente)?",
        r"página de error",
        r"(?:(?:se )?ha (?:habido|ocurrido|producido)|ocurrió|se produjo) un error",
        r"demasiadas (?:peticiones|solicitudes)", r"(?:petición|solicitud) incorrecta",
    ),
    error_text=(
        "página que buscas|página que busca no|página que estás buscando|página que está buscando"
        "|página que has solicitado|página que ha solicitado|página que intentas",
        "página solicitada|url solicitada",
        "página no existe|página ya no existe|página no está disponible"
        "|página ya no está disponible",
        "página a la que intenta|contenido que buscas|contenido que busca no",
        "no se encuentra la página|no se encontró la página|no se ha encontrado la página"
        "|no se ha podido encontrar la página|no se ha podido encontrar esta página"
        "|no encontramos la página|no hemos encontrado la página"
        "|no podemos encontrar la página",
        "página no se ha encontrado|página no ha sido encontrada|página no pudo ser encontrada"
        "|página no se puede encontrar",
        "parece que no se ha encontrado nada en esta|parece que no hemos encontrado nada en esta"
        "|parece que no se encontró nada en esta",
        "artículo que buscas|artículo que busca no|artículo que estás buscando"
        "|artículo que está buscando",
        "permiso para acceder a esta página|permiso para ver esta página"
        "|permisos para acceder a esta página|permisos para ver esta página"
        "|autorización para acceder a esta página|autorización para ver esta página"
        "|permiso para acceder a este sitio|permiso para acceder a este recurso",
        "enlace que seguiste|enlace que has seguido|enlace que ha seguido",
        "página puede haber sido|página pudo haber sido|página puede haberse",
    ),
    consent_titles=(
        r"antes de (?:acceder|continuar|ir|seguir)(?: (?:a|con|en|hacia) [^|]{1,40}?)?",
        r"(?:cuidamos|respetamos|valoramos) (?:su|tu) privacidad",
        r"(?:su|tu) privacidad (?:es importante(?: para nosotros)?|nos importa)",
        r"(?:ajustes|configuración|configurar|gestión|gestionar|opciones|preferencias) "
        r"(?:(?:de|de las|las|sus|tus) )?(?:consentimiento|cookies|privacidad)",
    ),
    consent_text=(
        "nuestros socios",
        "utilizamos cookies|usamos cookies",
        "cookies y datos|cookies y otras|cookies y tecnologías|como cookies|como las cookies",
        "aceptar todo|aceptar todas|aceptar y continuar",
        "rechazar todo|rechazar todas",
        "anuncios personalizados|publicidad personalizada",
        "información en un dispositivo|información en su dispositivo|información en tu dispositivo",
        "interés legítimo|intereses legítimos",
        "su consentimiento|tu consentimiento",
        "geolocalización precisa|localización geográfica precisa",
    ),
    waiting="un momento",
    check_text=(
        "verifique que usted es un ser humano|verifique que es un ser humano"
        "|verifica que eres un ser humano|verifica que eres humano|confirme que es humano"
        "|confirma que eres humano",
        "verificando que usted es un ser humano|verificando que es un ser humano"
        "|verificando que eres humano",
        "necesita revisar la seguridad de su conexión"
        "|necesita verificar la seguridad de su conexión"
        "|debe verificar la seguridad de su conexión",
        "javascript y las cookies para continuar|javascript y cookies para continuar",
    ),
    block_text=(
        "usted ha sido bloqueado|has sido bloqueado|por qué he sido bloqueado"
        "|por qué me han bloqueado",
        "su acceso ha sido bloqueado|tu acceso ha sido bloqueado",
        "su dirección ip ha sido bloqueada|tu dirección ip ha sido bloqueada",
    ),
    by="por",
    author="autor|autora|autores|redacción|texto",
    months="enero febrero marzo abril mayo junio julio agosto septiembre setiembre octubre "
           "noviembre diciembre ene feb mar abr may jun jul ago sep sept oct nov dic",
)

PORTUGUESE = Wording(
    fault="erro|erro http|código de erro",
    sorry="desculpe|lamentamos|ops|opa",
    error_titles=(
        r"(?:(?:a|essa|esta) )?página (?:web )?"
        r"(?:(?:procurada|requisitada|solicitada|que (?:você )?procura) )?"
        r"(?:não (?:(?:foi|pôde ser) )?encontrada|(?:está )?(?:indisponível|não disponível)"
        r"|não está (?:mais )?disponível|(?:já )?não existe(?: mais)?|inexistente)",
        r"não (?:conseguimos encontrar|encontramos|foi possível encontrar) (?:a|essa|esta) página",
        r"(?:(?:este|o) )?(?:arquivo|artigo|conteúdo|documento|ficheiro|recurso) "
        r"não (?:foi )?encontrado",
        r"(?:(?:matéria|notícia|url) )?não (?:foi )?encontrada|não encontrado",
        r"(?:o )?acesso (?:(?:está|foi) )?(?:negado|proibido|recusado|não autorizado)",
        r"erro (?:interno )?(?:de|do|no) servidor", r"erro interno", r"página de erro", r"erro",
        r"(?:(?:este|o) )?(?:serviço|servidor|site) (?:está )?(?:temporariamente )?"
        r"indisponível(?: temporariamente)?",
        r"ocorreu um erro", r"(?:muitas (?:requisições|solicitações)|demasiados pedidos)",
        r"(?:pedido inválido|requisição inválida)",
    ),
    error_text=(
        "página que procura não|página que você procura|página que está procurando"
        "|página que você está procurando|página que está a procurar|página que você busca"
        "|página que você está buscando|página que tentou acessar|página que tentou aceder"
        "|página que você tentou"
        "|página que solicitou|página que você solicitou",
        "página solicitada|página requisitada|página procurada",
        "url solicitada|url solicitado|endereço solicitado|endereço digitado",
        "página não existe|página já não existe",
        "página não foi encontrada|página não pôde ser encontrada|não encontramos a página"
        "|não foi possível encontrar a página|não conseguimos encontrar a página",
        "parece que nada foi encontrado neste|parece que nada foi encontrado nesta",
        "artigo que procura não|artigo que você procura|conteúdo que você procura"
        "|matéria que você procura|notícia que você procura",
        "permissão para acessar esta página|permissão para aceder a esta página"
        "|permissão para ver esta página|permissão para visualizar esta página"
        "|autorização para ver esta página|autorização para acessar esta página"
        "|permissão para acessar este site|permissão para acessar este recurso",
        "link que você seguiu|link que seguiu|link em que você clicou",
        "página pode ter sido",
    ),
    consent_titles=(
        r"antes de (?:aceder|acessar|continuar|ir|prosseguir)"
        r"(?: (?:a|ao|na|no|o|para|para o) [^|]{1,40}?)?",
        r"(?:nós )?(?:prezamos|respeitamos|valorizamos) (?:a )?sua privacidade",
        r"(?:a )?sua privacidade é importante(?: para nós)?",
        r"(?:ajustes|configurações|definições|gerenciar|gerir|gestão|opções|preferências) "
        r"(?:(?:de|dos|os) )?(?:consentimento|cookies|privacidade)",
    ),
    consent_text=(
        "nossos parceiros",
        "utilizamos cookies|usamos cookies",
        "cookies e dados|cookies e outras|cookies e tecnologias|como cookies|como os cookies",
        "aceitar tudo|aceitar todos",
        "rejeitar tudo|rejeitar todos|recusar tudo|recusar todos",
        "anúncios personalizados|publicidade personalizada",
        "informações em um dispositivo|informações num dispositivo|informações no dispositivo"
        "|informações no seu dispositivo",
        "interesse legítimo|interesses legítimos",
        "seu consentimento",
        "geolocalização precisa",
    ),
    waiting="um momento",
    check_text=(
        "verifique se você é humano|verifique que é humano|confirme que é humano"
        "|confirme que você é humano",
        "verificando se você é humano",
        "precisa verificar a segurança da sua conexão"
        "|precisa analisar a segurança da sua conexão"
        "|precisa de verificar a segurança da sua ligação",
        "javascript e os cookies para continuar|javascript e cookies para continuar",
    ),
    block_text=(
        "você foi bloqueado|por que fui bloqueado|por que eu fui bloqueado",
        "seu acesso foi bloqueado",
        "seu endereço ip foi bloqueado",
    ),
    by="por",
    author="autor|autora|autores|da redação|redação|texto",
    months="janeiro fevereiro março abril maio junho julho agosto setembro outubro novembro "
           "dezembro jan fev mar abr mai jun jul ago set out nov dez",
)

ITALIAN = Wording(
    fault="errore|errore http|codice errore",
    sorry="(?:siamo )?spiacenti|ci dispiace|ops",
    error_titles=(
        r"(?:(?:la|questa) )?pagina (?:web )?(?:(?:cercata|richiesta|che cerchi) )?"
        r"(?:non (?:è stata )?trovata|non (?:è (?:più )?)?disponibile|non esiste(?: più)?"
        r"|inesistente)",
        r"(?:impossibile trovare|non abbiamo trovato|non troviamo) (?:la|questa) pagina",
        r"(?:l'|questo )?articolo non (?:trovato|(?:è (?:più )?)?disponibile)",
        r"(?:(?:contenuto|documento|elemento|file|risorsa|url) )?non trovat[oa]",
        r"(?:l')?accesso (?:è stato )?(?:negato|vietato|non (?:autorizzato|consentito))",
        r"errore (?:interno )?(?:(?:del|di) )?server(?: interno)?", r"errore interno",
        r"(?:(?:il|questo) )?(?:server|servizio|sito) (?:è )?"
        r"(?:(?:momentaneamente|temporaneamente) )?non disponibile",
        r"pagina (?:di )?errore", r"si è verificato un errore", r"errore",
        r"troppe richieste", r"richiesta non valida",
    ),
    error_text=(
        "pagina che stai cercando|pagina che cerchi|pagina che hai cercato"
        "|pagina che hai richiesto|pagina che si sta cercando|pagina che state cercando",
        "pagina richiesta|pagina cercata",
        "url richiesto|url richiesta|risorsa richiesta|indirizzo richiesto",
        "pagina non esiste",
        "pagina non è stata trovata|pagina non può essere trovata|impossibile trovare la pagina"
        "|non è stato possibile trovare la pagina|non è stato possibile trovare questa pagina",
        "non sia stato trovato nulla in questa posizione"
        "|non è stato trovato nulla in questa posizione",
        "articolo che stai cercando|articolo che cerchi",
        "permesso di accedere a questa pagina|permessi per accedere a questa pagina"
        "|autorizzazione per accedere a questa pagina|autorizzato ad accedere a questa pagina"
        "|autorizzato a visualizzare questa pagina",
        "non riusciamo a trovare la pagina|non abbiamo trovato la pagina",
        "link che hai seguito",
        "pagina potrebbe essere stata",
    ),
    consent_titles=(
        r"prima di (?:accedere|continuare|procedere|proseguire)(?: (?:a|su|verso) [^|]{1,40}?)?",
        r"(?:abbiamo a cuore la|diamo valore alla|rispettiamo la|teniamo alla) "
        r"(?:sua|tua|vostra) privacy",
        r"(?:la )?(?:sua|tua|vostra) privacy è importante(?: per noi)?",
        r"il rispetto della (?:sua|tua|vostra) privacy è la nostra priorità",
        r"(?:gestione|gestisci|impostazioni|opzioni|preferenze) "
        r"(?:(?:dei|del|della|di|i|sui|sulla) )?(?:consenso|cookie|privacy)",
    ),
    consent_text=(
        "nostri partner",
        "utilizziamo cookie|utilizziamo i cookie|usiamo cookie|usiamo i cookie",
        "cookie e dati|cookie e altre|cookie e altri|cookie e tecnologie|cookie o tecnologie"
        "|come i cookie",
        "accetta tutto|accetta tutti|accetta e continua",
        "rifiuta tutto|rifiuta tutti|continua senza accettare",
        "annunci personalizzati|pubblicità personalizzata",
        "informazioni su un dispositivo|informazioni su dispositivo|informazioni sul dispositivo"
        "|informazioni sul tuo dispositivo",
        "legittimo interesse|interesse legittimo|interessi legittimi",
        "tuo consenso|vostro consenso|suo consenso",
        "geolocalizzazione precisa",
    ),
    waiting="ci siamo quasi",
    check_text=(
        "verifica di essere umano|verifica che sei un essere umano|verifica che tu sia umano"
        "|verifica che tu sia un essere umano|conferma di essere umano",
        "deve verificare la sicurezza della connessione"
        "|deve verificare la sicurezza della tua connessione",
        "javascript e i cookie per continuare|javascript e cookie per continuare",
    ),
    block_text=(
        "sei stato bloccato|perché sono stato bloccato",
        "il tuo accesso è stato bloccato",
        "il tuo indirizzo ip è stato bloccato",
    ),
    by="di|a cura di",
    author="autore|autori|autrice|redazione|testo",
    months="gennaio febbraio marzo aprile maggio giugno luglio agosto settembre ottobre novembre "
           "dicembre gen feb mar apr mag giu lug ago set sett ott nov dic",
)

DUTCH = Wording(
    fault="fout|http-fout|foutcode|foutmelding",
    sorry="helaas|oeps|excuses",
    error_titles=(
        r"(?:(?:de|deze|die) )?(?:(?:gevraagde|gezochte|opgevraagde) )?pagina "
        r"(?:(?:is|kan|kon|werd) )?(?:helaas )?niet (?:meer )?(?:worden )?"
        r"(?:beschikbaar|gevonden)(?: worden)?",
        r"(?:(?:de|deze|die) )?(?:(?:gevraagde|opgevraagde) )?pagina bestaat niet(?: meer)?",
        r"(?:(?:dit|het) )?(?:artikel|bericht|bestand|document) (?:is )?niet (?:meer )?"
        r"(?:beschikbaar|gevonden)",
        r"niet gevonden",
        r"(?:de )?toegang (?:(?:is|werd) )?(?:geweigerd|ontzegd|verboden)|geen toegang",
        r"(?:interne )?serverfout", r"interne fout",
        r"(?:(?:de|deze) )?(?:dienst|server|service|site|website) (?:is )?"
        r"(?:(?:momenteel|tijdelijk) )?niet (?:beschikbaar|bereikbaar)",
        r"er is (?:een fout opgetreden|iets (?:fout|mis) ?gegaan)",
        r"foutpagina", r"foutmelding", r"fout",
        r"te veel (?:aanvragen|verzoeken)", r"ongeldig verzoek",
    ),
    error_text=(
        "pagina die je zoekt|pagina die u zoekt|pagina waar je naar zoekt"
        "|pagina waar u naar zoekt|pagina waarnaar je zoekt|pagina waarnaar u zoekt"
        "|pagina die je probeert|pagina die u probeert",
        "gevraagde pagina|gezochte pagina|gevraagde url",
        "pagina bestaat niet|pagina niet bestaat",
        "pagina kan niet worden gevonden|pagina is niet gevonden|pagina werd niet gevonden"
        "|pagina niet vinden|pagina niet kunnen vinden|pagina is niet meer beschikbaar",
        "lijkt niets gevonden te zijn op deze|lijkt erop dat er niets gevonden is op deze",
        "artikel dat je zoekt|artikel dat u zoekt",
        "geen toestemming om deze pagina|geen rechten om deze pagina"
        "|geen toegang tot deze pagina",
        "link die je hebt gevolgd|link die u hebt gevolgd|link die je volgde",
        "pagina is mogelijk verplaatst|pagina is mogelijk verwijderd",
    ),
    consent_titles=(
        r"voordat (?:je|u) (?:doorgaat|verder ?gaat)(?: naar [^|]{1,40}?)?",
        r"(?:we|wij) (?:geven om|respecteren|waarderen) (?:je|jouw|uw) privacy",
        r"(?:je|jouw|uw) privacy is belangrijk(?: voor ons)?",
        r"(?:cookie|cookies|privacy|toestemmings)[- ]?"
        r"(?:instellingen|keuzes|opties|toestemming|voorkeuren)",
    ),
    consent_text=(
        "onze partners",
        "wij gebruiken cookies|we gebruiken cookies|gebruiken wij cookies|gebruiken we cookies",
        "cookies en gegevens|cookies en vergelijkbare|cookies en soortgelijke|cookies en andere"
        "|zoals cookies",
        "alles accepteren|alle cookies accepteren|accepteer alles|alles toestaan",
        "alles afwijzen|alles weigeren|alle cookies weigeren|weiger alles",
        "gepersonaliseerde advertenties|gepersonaliseerde reclame",
        "informatie op een apparaat|informatie op je apparaat|informatie op uw apparaat",
        "gerechtvaardigd belang|gerechtvaardigde belangen",
        "je toestemming|jouw toestemming|uw toestemming",
        "precieze geolocatie|exacte geolocatie",
    ),
    waiting="een moment geduld",
    check_text=(
        "verifieer dat u een mens bent|verifieer dat je een mens bent"
        "|bevestig dat u een mens bent|bevestig dat je een mens bent",
        "controleren of u een mens bent|controleren of je een mens bent"
        "|verifiëren dat u een mens bent|gecontroleerd of u een mens bent",
        "moet de beveiliging van uw verbinding|moet de veiligheid van uw verbinding",
        "javascript en cookies in om door te gaan",
    ),
    block_text=(
        "u bent geblokkeerd|je bent geblokkeerd|waarom ben ik geblokkeerd",
        "uw toegang is geblokkeerd|je toegang is geblokkeerd",
        "uw ip-adres is geblokkeerd|je ip-adres is geblokkeerd",
    ),
    by="door",
    author="auteur|auteurs|geschreven door|tekst",
    months="januari februari maart april mei juni juli augustus september oktober november "
           "december jan feb mrt apr jun jul aug sep sept okt nov dec",
)

SWEDISH = Wording(
    fault="fel|http-fel|felkod",
    sorry="hoppsan|oj|ojdå|tyvärr|ursäkta|(?:vi )?beklagar",
    error_titles=(
        r"(?:den (?:(?:begärda|här|sökta) )?)?(?:artikeln|filen|sidan)(?: du söker)? "
        r"(?:hittades (?:ej|inte)|(?:kan|kunde) (?:ej|inte) hittas|gick inte att hitta"
        r"|finns (?:ej|inte)(?: längre)?|saknas|är inte tillgänglig)",
        r"(?:(?:artikel|sida) )?(?:hittades (?:ej|inte)|ej hittad)|sidan? saknas",
        r"(?:vi )?(?:kan|kunde) inte hitta (?:artikeln|sidan)|vi hittar inte sidan",
        r"åtkomst (?:förbjuden|nekad)|ingen åtkomst|behörighet saknas",
        r"(?:internt )?serverfel", r"internt fel", r"felsida", r"fel",
        r"(?:servern|tjänsten|webbplatsen) är (?:(?:för närvarande|tillfälligt) )?"
        r"(?:otillgänglig|(?:ej|inte) tillgänglig|ur funktion)",
        r"ett fel (?:har (?:inträffat|uppstått)|inträffade|uppstod)", r"något gick fel",
        r"för många (?:begäranden|förfrågningar)",
    ),
    error_text=(
        "sidan du söker|sidan som du söker|sidan du letar efter|sidan du försöker"
        "|sidan du begärde",
        "begärda sidan|sökta sidan|begärda url|begärda webbadressen",
        "sidan finns inte|sidan finns ej|sidan existerar inte",
        "sidan kunde inte hittas|sidan kan inte hittas|inte hitta sidan"
        "|gick inte att hitta sidan",
        "artikeln du söker|artikeln du letar efter",
        "behörighet att visa den här sidan|behörighet att se den här sidan"
        "|behörighet till den här sidan|åtkomst till den här sidan",
        "länken du följde|länken som du följde",
        "sidan kan ha flyttats|sidan kan ha tagits bort",
    ),
    consent_titles=(
        r"innan du (?:fortsätter|går vidare)(?: till [^|]{1,40}?)?",
        r"vi (?:bryr oss om|respekterar|värdesätter|värnar om) din (?:personliga )?integritet",
        r"din integritet är viktig(?: för oss)?",
        r"(?:hantera )?(?:cookie|integritets|samtyckes)[- ]?inställningar"
        r"|inställningar för (?:cookies|integritet|kakor|samtycke)"
        r"|hantera (?:cookies|kakor|samtycke)",
    ),
    consent_text=(
        "våra partner|våra samarbetspartner",
        "vi använder cookies|använder vi cookies|vi använder kakor|använder vi kakor",
        "cookies och data|cookies och liknande|kakor och liknande|som cookies",
        "godkänn alla|acceptera alla|godkänn allt|acceptera allt",
        "avvisa alla|avvisa allt|neka alla",
        "anpassade annonser|personanpassade annonser|anpassad reklam|anpassad annonsering",
        "information på en enhet|information på din enhet",
        "berättigat intresse|berättigade intressen",
        "ditt samtycke",
        "exakt geografisk",
    ),
    waiting="ett ögonblick",
    check_text=(
        "bekräfta att du är en människa|bekräfta att du är människa"
        "|verifiera att du är en människa|verifiera att du är människa",
        "verifierar att du är en människa|verifierar att du är människa"
        "|kontrollerar att du är en människa",
        "behöver granska säkerheten för din anslutning"
        "|måste granska säkerheten för din anslutning"
        "|behöver kontrollera säkerheten för din anslutning",
        "javascript och cookies för att fortsätta",
    ),
    block_text=(
        "du har blivit blockerad|du har blockerats|varför har jag blivit blockerad"
        "|varför har jag blockerats",
        "din åtkomst har blockerats|din åtkomst har spärrats",
        "din ip-adress har blockerats|din ip-adress är blockerad"
        "|din ip-adress har spärrats",
    ),
    by="av",
    author="författare|skribent|text|text av",
    months="januari februari mars april maj juni juli augusti september oktober november december "
           "jan feb mar apr jun jul aug sep sept okt nov dec",
)

DANISH = Wording(
    fault="fejl|http-fejl|fejlkode",
    sorry="(?:vi )?beklager|desværre|hovsa|undskyld|ups",
    error_titles=(
        r"(?:den (?:(?:anmodede|søgte|ønskede) )?)?(?:artiklen|filen|siden|side)(?: du søger)? "
        r"(?:(?:(?:blev|er) )?ikke fundet|(?:kan|kunne) ikke findes"
        r"|(?:eksisterer|findes) (?:desværre )?ikke(?: længere)?|er ikke (?:længere )?tilgængelig)",
        r"ikke fundet", r"(?:vi )?(?:kan|kunne) ikke finde siden",
        r"adgang(?:en)? (?:(?:blev|er) )?(?:forbudt|nægtet)|ingen adgang",
        r"(?:intern )?serverfejl", r"intern fejl", r"fejlside", r"fejl",
        r"(?:hjemmesiden|serveren|tjenesten|webstedet) er (?:midlertidigt )?"
        r"(?:utilgængelig|ikke tilgængelig)",
        r"der (?:er (?:opstået|sket)|opstod|skete) en fejl", r"noget gik galt",
        r"for mange (?:anmodninger|forespørgsler)",
    ),
    error_text=(
        "siden du leder efter|siden, du leder efter|side du leder efter|side, du leder efter"
        "|siden, du søger|siden, du prøver",
        "ønskede side|søgte side|anmodede side|ønskede url",
        "siden findes ikke|siden findes desværre ikke|siden eksisterer ikke",
        "siden kunne ikke findes|siden kan ikke findes|ikke finde siden"
        "|siden er ikke længere tilgængelig",
        "artiklen du leder efter|artiklen, du leder efter",
        "tilladelse til at se denne side|rettigheder til at se denne side"
        "|adgang til denne side",
        "linket, du fulgte|linket du fulgte",
        "siden kan være flyttet|siden kan være slettet|siden kan være blevet flyttet"
        "|siden kan være blevet slettet",
    ),
    consent_titles=(
        r"før du (?:fortsætter|går videre)(?: til [^|]{1,40}?)?",
        r"vi (?:passer på|respekterer|værdsætter|værner om) dit privatliv",
        r"dit privatliv er vigtigt(?: for os)?",
        r"(?:administrer )?(?:cookie|privatlivs|samtykke)[- ]?(?:indstillinger|præferencer)"
        r"|indstillinger for (?:cookies|privatliv|samtykke)|administrer (?:cookies|samtykke)",
    ),
    consent_text=(
        "vores partnere",
        "vi bruger cookies|bruger vi cookies|vi anvender cookies|anvender vi cookies",
        "cookies og data|cookies og lignende|som cookies",
        "accepter alle|accepter alt|tillad alle",
        "afvis alle|afvis alt",
        "tilpassede annoncer|tilpasset annoncering|personlige annoncer|målrettet annoncering",
        "oplysninger på en enhed|oplysninger på din enhed",
        "legitim interesse|legitime interesser",
        "dit samtykke",
        "præcis geografisk|præcise geografiske",
    ),
    waiting="lige et øjeblik|et øjeblik",
    check_text=(
        "bekræft, at du er et menneske|bekræft at du er et menneske"
        "|bekræft, at du er menneske|bekræft at du er menneske",
        "bekræfter, at du er et menneske|verificerer, at du er et menneske"
        "|kontrollerer, at du er et menneske|kontrollerer, om du er et menneske",
        "skal gennemgå sikkerheden af din forbindelse"
        "|skal kontrollere sikkerheden af din forbindelse",
        "javascript og cookies for at fortsætte",
    ),
    block_text=(
        "du er blevet blokeret|hvorfor er jeg blevet blokeret",
        "din adgang er blevet blokeret|din adgang er blokeret",
        "din ip-adresse er blevet blokeret|din ip-adresse er blokeret",
    ),
    by="af",
    author="forfatter|skrevet af|tekst",
    months="januar februar marts april maj juni juli august september oktober november december "
           "jan feb mar apr jun jul aug sep sept okt nov dec",
)

NORWEGIAN = Wording(
    fault="feil|http-feil|feilkode",
    sorry="(?:vi )?beklager|dessverre|oisann|ops",
    error_titles=(
        r"(?:den (?:(?:forespurte|ønskede) )?)?(?:artikkelen|filen|side|siden)"
        r"(?: du (?:leter etter|søker))? "
        r"(?:(?:(?:ble|er) )?ikke funnet|(?:kan|kunne) ikke (?:bli funnet|finnes)"
        r"|(?:eksisterer|finnes) (?:dessverre )?ikke(?: lenger)?"
        r"|er ikke (?:lenger )?tilgjengelig)",
        r"ikke funnet",
        r"(?:vi )?(?:fant ikke|finner ikke|kan ikke finne|kunne ikke finne) siden",
        r"(?:adgang|tilgang)(?:en)? (?:(?:ble|er) )?(?:avvist|forbudt|nektet)|ingen tilgang",
        r"(?:intern )?(?:server|tjener)feil", r"intern feil", r"feilside", r"feil",
        r"(?:nettsiden|nettstedet|serveren|tjenesten) er (?:midlertidig )?"
        r"(?:utilgjengelig|ikke tilgjengelig)",
        r"det (?:har (?:oppstått|skjedd)|oppstod|skjedde) en feil", r"noe gikk galt",
        r"for mange forespørsler",
    ),
    error_text=(
        "siden du leter etter|siden du ser etter|siden du spør etter|siden du prøver å nå"
        "|siden du prøver å åpne",
        "forespurte siden|ønskede siden|forespurte url",
        "siden finnes ikke|siden finnes dessverre ikke|siden eksisterer ikke",
        "siden kunne ikke finnes|siden kan ikke finnes|ikke finne siden"
        "|siden er ikke lenger tilgjengelig",
        "artikkelen du leter etter|saken du leter etter",
        "tillatelse til å se denne siden|rettigheter til å se denne siden"
        "|tilgang til denne siden",
        "lenken du fulgte|lenken du har fulgt",
        "siden kan være flyttet|siden kan være slettet|siden kan ha blitt flyttet"
        "|siden kan ha blitt slettet",
    ),
    consent_titles=(
        r"før du (?:fortsetter|går videre)(?: til [^|]{1,40}?)?",
        r"vi (?:bryr oss om|respekterer|tar vare på|verdsetter) "
        r"(?:ditt personvern|ditt privatliv|personvernet ditt)",
        r"(?:ditt personvern|personvernet ditt) er viktig(?: for oss)?",
        r"(?:administrer )?(?:cookie|personvern|samtykke)[- ]?(?:innstillinger|preferanser|valg)"
        r"|innstillinger for (?:cookies|informasjonskapsler|personvern|samtykke)"
        r"|administrer (?:cookies|informasjonskapsler|samtykke)",
    ),
    consent_text=(
        "våre partnere|våre samarbeidspartnere",
        "vi bruker informasjonskapsler|bruker vi informasjonskapsler|vi bruker cookies"
        "|bruker vi cookies",
        "informasjonskapsler og data|informasjonskapsler og lignende|cookies og lignende"
        "|som informasjonskapsler|som cookies",
        "godta alle|godta alt|aksepter alle|tillat alle",
        "avvis alle|avvis alt|avslå alle",
        "tilpassede annonser|tilpasset annonsering|tilpasset reklame",
        "informasjon på en enhet|informasjon på enheten din|informasjon på din enhet",
        "berettiget interesse|berettigede interesser",
        "ditt samtykke|samtykket ditt",
        "nøyaktig geografisk",
    ),
    waiting="bare et øyeblikk|et øyeblikk",
    check_text=(
        "bekreft at du er et menneske|bekreft at du er menneske"
        "|verifiser at du er et menneske",
        "bekrefter at du er et menneske|verifiserer at du er et menneske"
        "|sjekker at du er et menneske|sjekker om du er et menneske",
        "må gjennomgå sikkerheten til tilkoblingen"
        "|må kontrollere sikkerheten til tilkoblingen",
        "javascript og informasjonskapsler for å fortsette|javascript og cookies for å fortsette",
    ),
    block_text=(
        "du har blitt blokkert|du er blitt blokkert|du er blokkert"
        "|hvorfor har jeg blitt blokkert|hvorfor er jeg blokkert",
        "tilgangen din er blokkert|tilgangen din har blitt blokkert",
        "ip-adressen din er blokkert|ip-adressen din har blitt blokkert"
        "|din ip-adresse er blokkert",
    ),
    by="av",
    author="forfatter|journalist|skrevet av|tekst",
    months="januar februar mars april mai juni juli august september oktober november desember "
           "jan feb mar apr jun jul aug sep sept okt nov des",
)

POLISH = Wording(
    fault="błąd|błąd http|kod błędu",
    sorry="przepraszamy|niestety|przykro nam|ojej|ups",
    error_titles=(
        r"(?:(?:podana|szukana|ta|żądana) )?(?:strona|podstrona) (?:o podanym adresie )?"
        r"(?:nie (?:została )?(?:odnaleziona|znaleziona)|nie istnieje"
        r"|(?:jest )?(?:(?:chwilowo|tymczasowo) )?niedostępna)",
        r"nie (?:można znaleźć|możemy znaleźć|odnaleziono|znaleziono) "
        r"(?:(?:podanej|takiej|tej|żądanej) )?(?:artykułu|pliku|strony)",
        r"(?:artykuł|dokument|plik|zasób) nie (?:istnieje|został znaleziony)",
        r"nie znaleziono", r"nie ma takiej strony",
        r"odmowa dostępu|dostęp (?:został )?(?:zablokowany|zabroniony)|brak (?:dostępu|uprawnień)",
        r"(?:wewnętrzny )?błąd (?:wewnętrzny )?serwera", r"błąd wewnętrzny",
        r"(?:serwer|serwis|usługa|witryna) (?:jest )?(?:(?:chwilowo|tymczasowo) )?niedostępn[ay]",
        r"strona błędu", r"wystąpił (?:nieoczekiwany )?błąd", r"coś poszło nie tak", r"błąd",
        r"zbyt wiele żądań", r"nieprawidłowe żądanie",
    ),
    error_text=(
        "strona, której szukasz|strony, której szukasz|stronę, której szukasz"
        "|strona której szukasz|strona, której poszukujesz",
        "szukana strona|szukanej strony|żądana strona|żądanej strony",
        "żądany adres|żądanego adresu|żądanego url",
        "strona nie istnieje|strona już nie istnieje|nie ma takiej strony",
        "strona nie została znaleziona|strona nie została odnaleziona"
        "|nie możemy znaleźć strony|nie można znaleźć strony|nie udało się znaleźć strony"
        "|nie mogliśmy znaleźć strony",
        "artykuł, którego szukasz",
        "uprawnień do tej strony|uprawnień do przeglądania tej strony|dostępu do tej strony",
        "strona mogła zostać usunięta|strona mogła zostać przeniesiona"
        "|strona została prawdopodobnie usunięta|strona została prawdopodobnie przeniesiona",
    ),
    consent_titles=(
        r"zanim przejdziesz (?:dalej|do [^|]{1,40}?)",
        r"(?:cenimy|dbamy o|szanujemy) (?:państwa|twoją|waszą) prywatność",
        r"(?:państwa|twoja) prywatność jest (?:dla nas )?ważna(?: dla nas)?",
        r"(?:preferencje|ustawienia|zarządzaj|zarządzanie) "
        r"(?:(?:plikami |plików )?cookies?|prywatności|prywatnością|zgodami|zgody|zgód)",
    ),
    consent_text=(
        "nasi partnerzy|naszymi partnerami|naszych partnerów|zaufani partnerzy"
        "|zaufanych partnerów|zaufanymi partnerami",
        "używamy plików cookie|korzystamy z plików cookie|wykorzystujemy pliki cookie"
        "|stosujemy pliki cookie|używamy cookies",
        "plików cookie i danych|plików cookie i podobnych|jak pliki cookie",
        "akceptuj wszystko|akceptuj wszystkie|akceptuję wszystkie",
        "odrzuć wszystko|odrzuć wszystkie",
        "spersonalizowane reklamy|spersonalizowanych reklam|reklamy spersonalizowane"
        "|reklam spersonalizowanych",
        "informacji na urządzeniu|informacje na urządzeniu",
        "uzasadniony interes|uzasadnionego interesu",
        "twoja zgoda|twoją zgodę|twojej zgody|wycofać zgodę",
        "danych geolokalizacyjnych",
    ),
    waiting="cierpliwości",
    check_text=(
        "zweryfikuj, że jesteś człowiekiem|potwierdź, że jesteś człowiekiem",
        "weryfikacja, czy jesteś człowiekiem|weryfikujemy, czy jesteś człowiekiem"
        "|sprawdzamy, czy jesteś człowiekiem",
        "musi sprawdzić bezpieczeństwo połączenia"
        "|musi sprawdzić bezpieczeństwo twojego połączenia",
        "javascript i pliki cookie, aby kontynuować|javascript i plików cookie, aby kontynuować",
    ),
    block_text=(
        "zostałeś zablokowany|dlaczego zostałem zablokowany",
        "twój dostęp został zablokowany",
        "twój adres ip został zablokowany",
    ),
    author="autor|autorka|autorzy|opracował|opracowała|oprac.|tekst",
    months="stycznia lutego marca kwietnia maja czerwca lipca sierpnia września października "
           "listopada grudnia sty lut kwi cze lip sie wrz paź lis gru",
)

RUSSIAN = Wording(
    fault="ошибка|ошибка http|код ошибки",
    sorry="извините|к сожалению|ой|приносим извинения|простите|упс",
    error_titles=(
        r"(?:(?:данная|запрашиваемая|запрошенная|искомая|эта) )?(?:вами )?страница (?:вами )?"
        r"(?:(?:больше )?не (?:доступна|найдена|обнаружена|существует)|недоступна"
        r"|отсутствует|удалена)",
        r"такой страницы (?:больше нет|не существует|нет)",
        r"(?:новость|публикация|статья) (?:не найдена|не существует|удалена)",
        r"(?:(?:документ|материал|раздел|ресурс|файл) )?не найден", r"не найден[ао]",
        r"(?:в доступе отказано|отказано в доступе|нет доступа|доступ "
        r"(?:к (?:ресурсу|сайту|странице) )?(?:закрыт|запрещен|ограничен|отклонен))",
        r"(?:внутренняя )?ошибка сервера", r"страница ошибки", r"ошибка",
        r"(?:сайт|сервер|сервис|служба) (?:временно )?недоступ(?:ен|на)",
        r"произошла ошибка", r"что-то пошло не так",
        r"слишком много запросов", r"(?:неверный|некорректный) запрос",
    ),
    error_text=(
        "страница, которую вы ищете|страницу, которую вы ищете|страницы, которую вы ищете"
        "|страница, которую вы искали|страница, которую вы запрашиваете"
        "|страница, которую вы запросили",
        "запрашиваемая страница|запрашиваемая вами страница|запрошенная страница"
        "|запрошенная вами страница|запрашиваемую страницу|запрашиваемой страницы",
        "запрошенный url|запрашиваемый url|запрашиваемый адрес|запрашиваемый ресурс",
        "страница не существует|страницы не существует|страница больше не существует"
        "|такой страницы нет",
        "возможно, она была удалена|возможно, она была перемещена|возможно, она удалена"
        "|возможно, страница была удалена|страница была удалена или|страница удалена или"
        "|страница была перемещена",
        "неправильно набран адрес|неправильно набрали адрес|неверно набран адрес"
        "|вы ошиблись в адресе|правильность введенного адреса",
        "статья, которую вы ищете|материал, который вы ищете",
        "прав для просмотра этой страницы|прав для доступа к этой странице"
        "|нет доступа к этой странице",
        "не удалось найти страницу|не можем найти страницу",
        "ссылка, по которой вы",
    ),
    consent_titles=(
        r"прежде чем (?:продолжить|перейти (?:в|к|на) [^|]{1,40}?)|перед тем как продолжить",
        r"мы (?:заботимся о|уважаем|ценим) ваш(?:ей|у) (?:конфиденциальност|приватност)[иь]",
        r"ваша (?:конфиденциальность|приватность) (?:важна для нас|нам важна)",
        r"(?:настройки|управление) (?:(?:файлами|файлов) )?"
        r"(?:cookies?|конфиденциальности|согласием|согласия)",
    ),
    consent_text=(
        "наши партнеры|нашими партнерами|наших партнеров",
        "мы используем файлы cookie|мы используем cookie|мы используем куки"
        "|используются файлы cookie",
        "файлы cookie и данные|файлы cookie и другие|файлы cookie и аналогичные"
        "|файлы cookie и похожие|такие как файлы cookie",
        "принять все",
        "отклонить все",
        "персонализированную рекламу|персонализированная реклама|персонализированной рекламы"
        "|персонализированные объявления",
        "информации на устройстве|информацию на устройстве|информации на вашем устройстве",
        "законный интерес|законные интересы|законного интереса|законных интересов",
        "ваше согласие|вашего согласия|отозвать согласие",
        "данные о местоположении|данных о местоположении",
    ),
    waiting="один момент",
    check_text=(
        "подтвердите, что вы человек",
        "проверяем, человек ли вы|проверяем, что вы человек|проверка того, что вы человек",
        "проверить безопасность вашего подключения|проверить безопасность вашего соединения",
        "javascript и файлы cookie, чтобы продолжить|javascript и cookie, чтобы продолжить",
        # Yandex's own check.
        "запросы отправляли вы, а не робот",
        "запросы с вашего устройства похожи на автоматические",
    ),
    block_text=(
        "вы были заблокированы|вы заблокированы|вас заблокировали"
        "|почему меня заблокировали|почему я заблокирован",
        "ваш доступ заблокирован|ваш доступ ограничен",
        "ваш ip-адрес заблокирован|ваш ip-адрес был заблокирован|ваш ip заблокирован",
    ),
    author="автор|авторы|корреспондент|подготовил|подготовила|текст",
    months="января февраля марта апреля мая июня июля августа сентября октября ноября декабря "
           "янв фев апр июн июл авг сен окт ноя дек",
)

TURKISH = Wording(
    fault="hata|hatası|hata kodu|http hatası",
    sorry="üzgünüz|maalesef|özür dileriz|hay aksi|ups",
    error_titles=(
        r"(?:(?:aradığınız|bu|istediğiniz|istenen|talep ettiğiniz"
        r"|(?:görüntülemek|ulaşmak) istediğiniz) )?(?:web )?"
        r"(?:dosya|haber|içerik|makale|sayfa|sayfası) "
        r"(?:bulunamadı|bulunamıyor|bulunmamaktadır|kaldırılmış|kullanılamıyor"
        r"|(?:artık )?mevcut değil(?:dir)?)",
        r"bulunamadı", r"erişim (?:engellendi|izni yok|reddedildi|yasaklandı)",
        r"(?:(?:dahili|iç) )?sunucu hatası", r"hata sayfası", r"hata",
        r"(?:hizmet|servis|site|sunucu) (?:(?:geçici olarak|şu anda) )?"
        r"(?:erişilemiyor|hizmet dışı|kullanılamaz|kullanılamıyor)",
        r"(?:bir )?hata (?:meydana geldi|oluştu)", r"bir şeyler (?:ters|yanlış) gitti",
        r"çok fazla istek", r"geçersiz istek",
    ),
    error_text=(
        "aradığınız sayfa|aradığınız haber|aradığınız içerik",
        "istediğiniz sayfa|çalıştığınız sayfa|istenen sayfa|istenilen sayfa"
        "|talep edilen sayfa",
        "istenen url|istenilen url",
        "sayfa mevcut değil|sayfa artık mevcut değil|böyle bir sayfa",
        "sayfa kaldırılmış|sayfa silinmiş|sayfa taşınmış",
        "bu sayfaya erişim izniniz|bu sayfaya erişim yetkiniz|bu sayfaya erişme izniniz"
        "|bu sayfayı görüntüleme",
        "sayfayı bulamadık|sayfayı bulamıyoruz",
        "tıkladığınız bağlantı|takip ettiğiniz bağlantı",
    ),
    consent_titles=(
        r"(?:[^|]{1,40}? )?(?:devam etmeden|geçmeden) önce",
        r"gizliliğin(?:ize|izi) (?:değer veriyoruz|önem veriyoruz|önemsiyoruz)",
        r"gizliliğiniz bizim için önemli(?:dir)?",
        r"(?:çerez|gizlilik|onay) (?:ayarları|seçenekleri|tercihleri|yönetimi)",
    ),
    consent_text=(
        "ortaklarımız",
        "çerez kullanıyoruz|çerezleri kullanıyoruz|çerezler kullanıyoruz",
        "çerezleri ve verileri|çerezler ve benzeri|çerezler gibi|çerez ve benzeri",
        "tümünü kabul|hepsini kabul",
        "tümünü reddet|hepsini reddet",
        "kişiselleştirilmiş reklam",
        "cihazdaki bilgilere|cihazınızdaki bilgilere",
        "meşru menfaat|meşru çıkar",
        "onayınızı|açık rıza",
        "kesin konum",
    ),
    waiting="bir dakika lütfen|lütfen bekleyin",
    check_text=(
        "insan olduğunuzu doğrulayın|insan olduğunuzu onaylayın",
        "insan olduğunuz doğrulanıyor|gerçek kişi olduğunuz doğrulanıyor",
        "bağlantınızın güvenliğini gözden geçirmesi|bağlantınızın güvenliğini incelemesi"
        "|bağlantınızın güvenliğini kontrol etmesi",
        "javascript ve çerezleri etkinleştirin|javascript'i ve çerezleri etkinleştirin",
    ),
    block_text=(
        "engellendiniz|neden engellendim",
        "erişiminiz engellendi|erişiminiz engellenmiştir",
        "ip adresiniz engellendi|ip adresiniz engellenmiştir|ip adresiniz yasaklandı",
    ),
    author="haber|haberi yazan|muhabir|yazan|yazar|yazı",
    months="ocak şubat mart nisan mayıs haziran temmuz ağustos eylül ekim kasım aralık",
)

JAPANESE = Wording(
    fault="エラー|エラーコード|httpエラー|httpステータス",
    sorry="申し訳(?:ありません|ございません)(?:が)?|すみません|ごめんなさい",
    error_titles=(
        r"(?:(?:お探し|お求め|ご希望|ご指定|指定|該当)(?:の|された|する))?(?:この)?"
        r"(?:コンテンツ|ファイル|ページ|記事|url)(?:が|は)"
        r"(?:(?:見つかりません|見つけられません|存在しません|ありません|表示できません)(?:でした)?"
        r"|ご利用いただけません|公開されていません|削除されました)",
        r"見つかりません(?:でした)?",
        r"(?:この(?:サイト|ページ)への)?アクセス(?:拒否|禁止|できません(?:でした)?"
        r"|(?:が|は)(?:拒否|禁止|制限)され(?:ています|ました)|権(?:限)?がありません)",
        r"(?:内部)?サーバー?(?:内部)?エラー", r"エラーページ", r"エラー",
        r"(?:サーバー?|サービス|サイト)は(?:一時的に|現在)?(?:ご利用いただけません|利用できません)",
        r"エラーが発生しました", r"リクエストが多すぎます",
    ),
    error_text=(
        "お探しのページ|お探しの記事|お探しのurl|お探しのコンテンツ",
        "ご指定のページ|ご指定の記事|ご指定のurl|指定されたページ|指定されたurl|指定したページ",
        "アクセスしようとしたページ|アクセスしようとしているページ|ご覧になろうとしているページ"
        "|リクエストされたページ|リクエストされたurl|要求されたurl",
        "ページは見つかりません|ページは存在しません|ページは存在しない",
        "掲載期間が終了|掲載期間を過ぎ|記事の掲載を終了|記事の公開期間が終了|記事の公開を終了",
        "ページが移動|ページは移動|ページが削除|ページは削除",
        "urlをご確認|urlを確認してください|アドレスをご確認|アドレスを確認してください"
        "|入力されたurl|入力したurl|入力されたアドレス",
        "ページを表示する権限|ページにアクセスする権限|ページへのアクセス権",
    ),
    consent_titles=(
        r"[^|]{1,40}?に(?:アクセスする|移動する|進む)前に|続(?:行する|ける)前に",
        r"(?:(?:お客様|ユーザー|皆様)の)?プライバシーを(?:大切に|尊重|重視)し(?:ています|ます)",
        r"(?:cookie|クッキー|プライバシー)(?:の)?(?:管理|設定|同意)",
    ),
    consent_text=(
        "当社のパートナー|弊社のパートナー|パートナー企業|パートナーは",
        "cookieを使用|cookieを利用|クッキーを使用|クッキーを利用",
        "cookieとデータ|cookieなど|cookieや類似|cookieおよび類似|cookie等",
        "すべて同意|すべてに同意|すべて受け入れ|すべて許可|すべて承諾|すべてのcookieを受け入れ",
        "すべて拒否|すべてのcookieを拒否",
        "パーソナライズされた広告|パーソナライズド広告|パーソナライズ広告|広告のパーソナライズ",
        "デバイス上の情報|端末上の情報|デバイスに保存|端末に保存",
        "正当な利益",
        "同意を撤回|同意の撤回",
        "正確な位置情報",
    ),
    waiting="しばらくお待ちください|少々お待ちください",
    check_text=(
        "人間であることを確認します|人間であることを確認しています|人間であることを確認してください",
        "接続のセキュリティを確認する必要|接続のセキュリティを確認しています"
        "|接続の安全性を確認する必要",
        "javascriptとcookieを有効に",
    ),
    block_text=(
        "アクセスがブロックされました|アクセスはブロックされました|アクセスがブロックされています"
        "|アクセスを制限しています|ブロックされたのはなぜ",
        "お客様のipアドレス|ご利用のipアドレスからの|お使いのipアドレスからの",
    ),
    author="文|文・写真|取材・文|執筆|筆者|著者|構成",
)

SIMPLIFIED_CHINESE = Wording(
    fault="错误|错误代码|错误码|http错误|http状态",
    sorry="(?:很|非常)?抱歉|对不起|哎呀|啊哦",
    error_titles=(
        r"(?:(?:您|你)所?要?(?:查看|查找|打开|访问|浏览|请求|寻找|找)的)?(?:本|此|该|这个)?"
        r"(?:内容|文件|文章|新闻|网页|网址|资源|链接|页面)"
        r"(?:不可用|不存在|未找到|没有找到|没找到|找不到了?|无法找到|无法显示|无法访问"
        r"|不见了|已不存在|已失效|已被?删除)(?:或已被?删除)?",
        r"(?:找不到|未找到|没有找到|无法找到)(?:(?:您|你)所?要?(?:访问的|请求的|的))?"
        r"(?:此|该|这个)?(?:内容|文件|文章|网页|资源|页面|页)?",
        r"拒绝访问|禁止访问|无权访问|访问(?:受限|遭拒|被拒绝?|被禁止)|没有(?:访问)?权限",
        r"服务器(?:内部)?错误|内部服务器错误|服务器出错了?",
        r"(?:服务|服务器|网站)(?:暂时)?(?:不可用|无法使用|无法访问)",
        r"(?:系统|页面)?(?:出错|错误)(?:了|啦|提示|页|页面)?", r"发生错误",
        r"请求过多", r"错误的?请求",
    ),
    error_text=(
        "您访问的页面|你访问的页面|您访问的网页|您访问的文章|您访问的内容|您请求的页面|您请求的网页"
        "|您查找的页面|您浏览的页面|您打开的页面|您所访问的|您所请求的|您所查找的",
        "您要访问的|你要访问的|您要查找的|您要查看的|您想访问的|您要找的页面|你要找的页面"
        "|您要找的网页|你要找的网页|您要找的内容|您要找的文章|您正在寻找的页面|您正在查找的页面",
        "所请求的url|请求的url|所请求的资源",
        "页面可能已|网页可能已",
        "请检查网址|请检查您输入的|您输入的网址|您输入的地址|网址有错误|网址已失效",
        "没有权限访问此|没有权限访问该|没有权限查看此|没有权限查看该|没有访问此|没有访问该"
        "|无权访问此|无权访问该",
        "您点击的链接|你点击的链接",
    ),
    consent_titles=(
        r"在?继续(?:(?:使用|前往|浏览|访问)[^|]{1,40}?)?之?前",
        r"我们(?:非常)?(?:尊重|重视)(?:您|你)的隐私权?",
        r"(?:您|你)的隐私(?:对我们)?(?:很|非常|至关)重要",
        r"(?:cookies?|隐私)(?:偏好)?(?:偏好|管理|设置|选项)|管理cookies?",
    ),
    consent_text=(
        "合作伙伴",
        "使用cookie",
        "cookie和数据|cookie等|cookies等|cookie和类似|cookies和类似|cookie及类似|cookies及类似",
        "全部接受|接受所有|接受全部|全部同意",
        "全部拒绝|拒绝所有|拒绝全部",
        "个性化广告",
        "设备上的信息",
        "正当利益|合法利益",
        "撤回同意|撤回您的同意|撤销同意",
        "精确的地理位置|精确地理位置",
    ),
    waiting="请稍候|请稍等",
    check_text=(
        "验证您是真人|确认您是真人|验证你是真人|确认你是真人",
        "验证您是否是真人|验证您是否为真人|确认您是否是真人",
        "检查您的连接的安全性|检查您连接的安全性|检查您的连接安全性",
        "启用javascript和cookie",
    ),
    block_text=(
        "您已被阻止|您已被封锁|您已被拦截|您的访问被拦截|您的访问被阻止|您的访问被阻断"
        "|您的访问已被拦截|您的请求被拦截|您的访问过于频繁|为什么我被阻止|为什么我会被阻止",
        "您的ip地址:|您的ip地址已|您的ip地址被|您的ip:|您的ip已|您的ip被",
        # The firewalls of two large hosting services.
        "对网站造成安全威胁",
        "请求带有不合法参数",
        "网站管理员设置拦截",
    ),
    author="作者|文|撰文|撰稿|来源|编辑|责编|责任编辑",
)

TRADITIONAL_CHINESE = Wording(
    fault="錯誤|錯誤代碼|http錯誤|http狀態",
    sorry="(?:很|非常)?抱歉|對不起|哎呀",
    error_titles=(
        r"(?:(?:您|你)所?(?:欲|要)?(?:存取|尋找|找|查詢|瀏覽|要求|訪問|請求|造訪)的)?(?:本|此|該|這個)?"
        r"(?:內容|文章|新聞|檔案|網址|網頁|資源|連結|頁面)"
        r"(?:不存在|未找到|沒有找到|找不到了?|無法找到|無法顯示|無法使用|不見了"
        r"|已不存在|已失效|已被?(?:下架|刪除|移除))(?:或已被?(?:刪除|移除))?",
        r"(?:找不到|沒有找到|無法找到)(?:(?:您|你)所?要?(?:要求的|請求的|的))?"
        r"(?:此|該|這個|符合條件的)?(?:內容|文章|檔案|新聞|網頁|資源|頁面|頁)?",
        r"查無此?(?:文章|新聞|網頁|頁面|頁)",
        r"拒絕存取|禁止存取|無權存取|存取(?:遭拒|被拒絕?)|拒絕訪問|禁止訪問|訪問被拒絕?"
        r"|沒有(?:存取|訪問)?權限",
        r"伺服器(?:內部|發生)?錯誤|內部伺服器錯誤",
        r"(?:伺服器|服務|網站)(?:暫時|目前)?(?:不可用|無法使用|無法存取)",
        r"(?:系統|頁面)?錯誤(?:訊息|頁|頁面)?", r"發生錯誤",
        r"(?:要求|請求)過多",
    ),
    error_text=(
        "您所查詢的|您查詢的頁面|您查詢的網頁|您欲瀏覽的|您所瀏覽的|您瀏覽的頁面|您瀏覽的網頁"
        "|您請求的頁面|您請求的網頁|您要求的頁面|您要求的網頁|您訪問的頁面|您造訪的頁面"
        "|您造訪的網頁|您尋找的頁面|您所尋找的",
        "您要瀏覽的|您要訪問的|您要造訪的|您要查看的|您想瀏覽的|您要找的頁面|你要找的頁面"
        "|您要找的網頁|你要找的網頁|您要找的內容|您要找的文章|您正在尋找的頁面",
        "所要求的url|要求的url|請求的url|要求的網頁",
        "頁面可能已|網頁可能已",
        "請檢查網址|請確認網址|請檢查您輸入的|您輸入的網址|網址輸入錯誤",
        "沒有權限存取此|沒有權限存取這|沒有權限檢視此|沒有權限檢視這|沒有權限瀏覽此"
        "|無權存取此|無權存取這",
        "您點擊的連結|您點選的連結",
    ),
    consent_titles=(
        r"在?繼續(?:(?:使用|前往|瀏覽|造訪)[^|]{1,40}?)?之?前",
        r"我們(?:非常)?(?:尊重|重視)(?:您|你)的隱私權?",
        r"(?:您|你)的隱私權?(?:對我們)?(?:十分|很|非常)重要",
        r"(?:cookies?|隱私權?)(?:偏好)?(?:偏好|管理|設定|選項)|管理cookies?",
    ),
    consent_text=(
        "合作夥伴",
        "使用cookie",
        "cookie和資料|cookie與資料|cookie等|cookies等|cookie和類似|cookies和類似|cookie及類似"
        "|cookies及類似|cookie與類似|cookies與類似",
        "全部接受|接受所有|接受全部|全部同意",
        "全部拒絕|拒絕所有|拒絕全部",
        "個人化廣告|個性化廣告",
        "裝置上的資訊",
        "正當利益|合法利益",
        "撤回同意|撤回您的同意|撤銷同意",
        "精確的地理位置|精確地理位置",
    ),
    waiting="請稍候|請稍等",
    check_text=(
        "驗證您是真人|確認您是真人|驗證您是人類|確認您是人類",
        "驗證您是否為人類|確認您是否為人類|驗證您是否為真人|驗證您是否是真人",
        "檢閱您連線的安全性|檢查您連線的安全性|檢閱您的連線的安全性|檢查您的連線的安全性"
        "|檢查您的連線安全性",
        "啟用javascript和cookie|啟用javascript與cookie|啟用javascript及cookie",
    ),
    block_text=(
        "您已被封鎖|您已被阻擋|您的存取已被封鎖|您的連線已被封鎖|您的存取遭到封鎖"
        "|您的存取過於頻繁|為什麼我被封鎖|為什麼我會被封鎖",
        "您的ip位址:|您的ip位址已|您的ip位址被|您的ip地址:|您的ip地址已|您的ip地址被",
    ),
    author="作者|文|撰文|撰稿|來源|採訪|編譯|編輯|責編|責任編輯",
)

KOREAN = Wording(
    fault="오류|오류 코드|에러|에러 코드|http 오류|http 상태",
    sorry="(?:불편을 드려 )?죄송합니다|이런|앗",
    error_titles=(
        r"(?:(?:방문하시려는|요청하신|요청한|원하시는|이|접속하신|찾고 계신|찾으시는|해당) )?(?:웹 ?)?"
        r"(?:게시물|기사|뉴스|문서|콘텐츠|파일|페이지)(?:가|는|를|은|을|이)? ?"
        r"(?:(?:이용할|찾을|표시할) ?수 ?(?:없습니다|없어요|없음)|없습니다|삭제되었습니다"
        r"|존재하지 ?않(?:습니다|음))",
        r"(?:삭제된|잘못된|(?:찾을 ?수 ?)?없는|존재하지 ?않는) (?:게시물|기사|뉴스|문서|주소|페이지|url)(?:입니다)?",
        r"찾을 ?수 ?(?:없습니다|없음)",
        r"(?:액세스|접근|접속)(?:가|이)? ?(?:거부|금지|제한|차단)(?:되었습니다|됐습니다|됨)?",
        r"접근 ?권한(?:이)? ?(?:없습니다|없음)",
        r"(?:내부 )?서버 ?(?:내부 )?(?:에러|오류)",
        r"(?:사이트|서버|서비스)(?:를|에|을)? ?(?:일시적으로 )?(?:사용|이용|접속)할 ?수 ?"
        r"(?:없습니다|없음)",
        r"(?:에러|오류) ?(?:안내|페이지)?", r"(?:에러|오류)가 발생(?:하였습니다|했습니다)",
        r"요청이 너무 많습니다", r"잘못된 요청(?:입니다)?",
    ),
    error_text=(
        "요청하신 페이지|요청하신 기사|요청하신 url|요청하신 주소|요청하신 콘텐츠|요청한 페이지"
        "|요청한 url",
        "찾으시는 페이지|찾고 계신 페이지|찾으려는 페이지|찾으시는 기사|찾고 계신 기사",
        "방문하시려는 페이지|방문하신 페이지|접속하려는 페이지|접속하신 페이지|이동하려는 페이지"
        "|접근하려는 페이지",
        "페이지의 주소가 잘못|페이지 주소가 잘못|입력하신 주소|입력하신 url",
        "페이지의 주소가 변경|페이지 주소가 변경|페이지가 삭제|페이지가 이동",
        "존재하지 않는 페이지|페이지가 존재하지 않|페이지는 존재하지 않|삭제된 기사입니다"
        "|존재하지 않는 기사입니다",
        "페이지에 접근할|페이지에 대한 접근|페이지를 볼 수 있는 권한|페이지 접근 권한",
        "페이지를 일시적으로",
        "페이지를 찾지 못했",
        "클릭하신 링크",
    ),
    consent_titles=(
        r"(?:계속하기|[^|]{1,40}?로 (?:계속하기|이동하기)) 전에",
        r"(?:(?:고객님의|귀하의|여러분의) )?(?:개인 ?정보|프라이버시)(?:를|을) "
        r"(?:소중히|소중하게|존중|중요하게) ?(?:생각|여기|합)[^|]{1,6}?",
        r"(?:개인 ?정보(?: 보호)?|동의|쿠키) ?(?:관리|기본 ?설정|설정|옵션)",
    ),
    consent_text=(
        "당사의 파트너|저희 파트너|파트너사|파트너는|파트너가",
        "쿠키를 사용",
        "쿠키와 데이터|쿠키 및 데이터|쿠키 및 유사|쿠키와 유사|쿠키와 같은|쿠키 등",
        "모두 수락|모두 허용|모두 동의|전체 동의",
        "모두 거부|전체 거부",
        "맞춤 광고|맞춤형 광고|맞춤설정된 광고|개인화된 광고",
        "기기에 저장|기기의 정보|기기에 있는 정보",
        "정당한 이익",
        "동의를 철회|동의 철회",
        "정확한 위치",
    ),
    waiting="잠시만 기다리십시오|잠시만 기다려 ?주세요|잠시만 기다려 ?주십시오",
    check_text=(
        "사람인지 확인하십시오|사람인지 확인하세요",
        "사람인지 확인하는 중|사람인지 확인 중|사람인지 확인하고 있습니다",
        "연결 보안을 검토해야|연결의 보안을 검토해야|연결 보안을 확인해야|연결의 보안을 확인해야",
        "javascript와 쿠키를 활성화|javascript 및 쿠키를 활성화",
    ),
    block_text=(
        "접근이 차단되었습니다|접속이 차단되었습니다|접근이 차단됐습니다|접속이 차단됐습니다"
        "|차단되셨습니다|왜 차단되었",
        "귀하의 ip|고객님의 ip",
    ),
    author="글|글쓴이|작성자|취재|편집",
)

OTHER_LANGUAGES = (
    GERMAN, FRENCH, SPANISH, PORTUGUESE, ITALIAN, DUTCH, SWEDISH, DANISH, NORWEGIAN, POLISH,
    RUSSIAN, TURKISH, JAPANESE, SIMPLIFIED_CHINESE, TRADITIONAL_CHINESE, KOREAN,
)
# The words for a reporter, which stand beside the name in a byline. Japanese,
# Chinese and Korean papers print them where others print "by".
REPORTERS = "記者|记者|特派員|特派员|기자|특파원"
