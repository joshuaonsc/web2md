"""Error, block, check and consent pages are known in other languages too.

Every page, person, paper and place here is made up. Only the phrases the tool
looks for are such pages' own words. Each language has the four kinds of page
and a story that carries the same words, and the story has to come through on
one sign of an article alone: a byline, a date, its length, or a headline that
goes on. The rules for English wording stand apart, and what they refuse stays
refused whatever sign of another language the page shows.
"""

import re
import unicodedata

import pytest

import article2md_extract
import article2md_notices
from lxml import html as lxml_html
from test_article2md_check_pages import (
    BANNER, COPY, CODED_COPY, COPY_DATE, SAVED, _failure, _outcome, _page,
    forbid_test_network,
)

__all__ = ["forbid_test_network"]

# For each language: the plain name of an error page and what the page says; a
# consent page, a check page and a block page, each with its title; a headline
# that goes on; how a story is signed and dated; and a sentence of a story with
# none of the wording.
PAGES = {
    "german": {
        "name": "Seite nicht gefunden",
        "error": "Die gesuchte Seite wurde verschoben oder gelöscht. Bitte prüfen Sie die "
                 "Schreibweise oder beginnen Sie noch einmal auf der Startseite.",
        "consent": ("Bevor Sie zu Der Morgenbote weitergehen",
                    "Wir und unsere Partner setzen Cookies ein, um die Seite zu betreiben. Mit "
                    "„Alle akzeptieren“ stimmen Sie zu."),
        "check": ("Nur einen Moment…",
                  "Bestätigen Sie, dass Sie ein Mensch sind. Die Website muss die Sicherheit "
                  "Ihrer Verbindung überprüfen, bevor es weitergeht."),
        "block": ("Hinweis", "Ihr Zugriff wurde blockiert. Ihre IP-Adresse wurde gesperrt."),
        "goes_on": "Seite nicht gefunden: Wie das Netz vergisst",
        "byline": "Von Anna Beispiel",
        "date": "Donnerstag, 20. August 2026",
        "dateline": "BERLIN (abc) – Der Rat stimmte dem Plan zu.",
        "story": "Der Rat der erfundenen Stadt stimmte am Abend nach langer Debatte für den Hafen.",
    },
    "french": {
        "name": "Page introuvable",
        "error": "La page que vous recherchez a été déplacée ou supprimée. Vérifiez l’orthographe "
                 "ou recommencez depuis la page d’accueil.",
        "consent": ("Avant d’accéder à Le Matin d’Exemple",
                    "Nos partenaires et nous utilisons des cookies pour faire fonctionner le "
                    "site. Choisissez « Tout accepter » pour continuer."),
        "check": ("Un instant…",
                  "Vérifiez que vous êtes humain. Le site doit vérifier la sécurité de votre "
                  "connexion avant de continuer."),
        "block": ("Avis", "Votre accès a été bloqué. Votre adresse IP a été bloquée."),
        "goes_on": "Page introuvable : comment le Web oublie",
        "byline": "Par Anne Exemple",
        "date": "Publié le 20 août 2026 à 15h30",
        "dateline": "PARIS (ABC) – Le conseil a adopté le projet.",
        "story": "Le conseil de la ville imaginaire a voté dans la soirée le projet du port neuf.",
    },
    "spanish": {
        "name": "Página no encontrada",
        "error": "La página que buscas se ha movido o ya no está. Revisa la dirección o empieza "
                 "de nuevo desde la portada.",
        "consent": ("Antes de ir a El Diario de Ejemplo",
                    "Nuestros socios y nosotros guardamos datos para que el sitio funcione. "
                    "Elige «Aceptar todo» para seguir."),
        "check": ("Un momento…",
                  "Verifique que usted es un ser humano. El sitio necesita revisar la seguridad "
                  "de su conexión antes de continuar."),
        "block": ("Aviso",
                  "Su acceso ha sido bloqueado. Su dirección IP ha sido bloqueada."),
        "goes_on": "Página no encontrada: cómo olvida la red",
        "byline": "Por Ana Ejemplo",
        "date": "20 de agosto de 2026",
        "dateline": "MADRID (ABC) – El pleno aprobó el plan.",
        "story": "El pleno de la ciudad inventada votó por la noche a favor del nuevo puerto.",
    },
    "portuguese": {
        "name": "Página não encontrada",
        "error": "A página que você procura foi movida ou apagada. Confira o endereço ou comece "
                 "de novo pela capa.",
        "consent": ("Antes de continuar para o Diário de Exemplo",
                    "Nós e nossos parceiros guardamos dados para manter o site. Escolha “Aceitar "
                    "tudo” para seguir."),
        "check": ("Um momento…",
                  "Verifique se você é humano. O site precisa verificar a segurança da sua "
                  "conexão antes de continuar."),
        "block": ("Aviso", "Seu acesso foi bloqueado. Seu endereço IP foi bloqueado."),
        "goes_on": "Página não encontrada: como a rede esquece",
        "byline": "Por Ana Exemplo",
        "date": "20 de agosto de 2026",
        "dateline": "LISBOA (ABC) – A câmara aprovou o plano.",
        "story": "A câmara da cidade inventada votou à noite a favor do novo porto de pesca.",
    },
    "italian": {
        "name": "Pagina non trovata",
        "error": "La pagina che stai cercando è stata spostata o eliminata. Controlla "
                 "l’indirizzo o ricomincia dalla prima pagina.",
        "consent": ("Prima di continuare su Il Mattino d’Esempio",
                    "Noi e i nostri partner conserviamo dati per far funzionare il sito. Scegli "
                    "“Accetta tutto” per proseguire."),
        "check": ("Ci siamo quasi…",
                  "Verifica di essere umano. Il sito deve verificare la sicurezza della "
                  "connessione prima di proseguire."),
        "block": ("Avviso",
                  "Il tuo accesso è stato bloccato. Il tuo indirizzo IP è stato bloccato."),
        "goes_on": "Pagina non trovata: come la rete dimentica",
        "byline": "di Anna Esempio",
        "date": "20 agosto 2026",
        "dateline": "(ABC) - ROMA - Il consiglio ha approvato il piano.",
        "story": "Il consiglio della città inventata ha votato in serata a favore del nuovo porto.",
    },
    "dutch": {
        "name": "Pagina niet gevonden",
        "error": "De pagina die u zoekt is verplaatst of verwijderd. Controleer het adres of "
                 "begin opnieuw op de voorpagina.",
        "consent": ("Voordat je verdergaat naar De Voorbeeldkrant",
                    "Wij en onze partners bewaren gegevens om de site te laten werken. Kies "
                    "‘Alles accepteren’ om door te gaan."),
        "check": ("Een moment geduld…",
                  "Verifieer dat u een mens bent. De site moet de beveiliging van uw verbinding "
                  "controleren voordat u verdergaat."),
        "block": ("Melding", "Uw toegang is geblokkeerd. Uw IP-adres is geblokkeerd."),
        "goes_on": "Pagina niet gevonden: hoe het web vergeet",
        "byline": "Door Anna Voorbeeld",
        "date": "20 augustus 2026",
        "dateline": "DEN HAAG (ABC) - De raad stemde in met het plan.",
        "story": "De raad van de verzonnen stad stemde in de avond voor de nieuwe haven aan zee.",
    },
    "swedish": {
        "name": "Sidan hittades inte",
        "error": "Sidan du söker har flyttats eller tagits bort. Kontrollera adressen eller börja "
                 "om från förstasidan.",
        "consent": ("Innan du fortsätter till Exempelbladet",
                    "Vi och våra partner sparar uppgifter för att webbplatsen ska fungera. Välj "
                    "”Godkänn alla” för att gå vidare."),
        "check": ("Ett ögonblick…",
                  "Bekräfta att du är en människa. Webbplatsen behöver granska säkerheten för din "
                  "anslutning innan du går vidare."),
        "block": ("Meddelande", "Din åtkomst har blockerats. Din IP-adress har blockerats."),
        "goes_on": "Sidan hittades inte: så glömmer nätet",
        "byline": "Av Anna Exempel",
        "date": "Publicerad 20 augusti 2026",
        "dateline": "STOCKHOLM (ABC) – Kommunen godkände planen.",
        "story": "Fullmäktige i den påhittade staden röstade på kvällen för den nya hamnen.",
    },
    "danish": {
        "name": "Siden blev ikke fundet",
        "error": "Siden, du leder efter, er flyttet eller slettet. Tjek adressen, eller begynd "
                 "forfra på forsiden.",
        "consent": ("Før du fortsætter til Eksempelbladet",
                    "Vi og vores partnere gemmer oplysninger, så siden virker. Vælg »Accepter "
                    "alle« for at gå videre."),
        "check": ("Lige et øjeblik…",
                  "Bekræft, at du er et menneske. Hjemmesiden skal gennemgå sikkerheden af din "
                  "forbindelse, før du går videre."),
        "block": ("Besked", "Din adgang er blevet blokeret. Din IP-adresse er blevet blokeret."),
        "goes_on": "Siden blev ikke fundet: sådan glemmer nettet",
        "byline": "Af Anna Eksempel",
        "date": "20. august 2026",
        "dateline": "KØBENHAVN (ABC) – Byrådet godkendte planen.",
        "story": "Byrådet i den opdigtede by stemte om aftenen for den nye havn ved fjorden.",
    },
    "norwegian": {
        "name": "Fant ikke siden",
        "error": "Siden du leter etter er flyttet eller slettet. Sjekk adressen, eller begynn på "
                 "nytt fra forsiden.",
        "consent": ("Før du fortsetter til Eksempelavisen",
                    "Vi og våre partnere lagrer opplysninger for at nettstedet skal virke. Velg "
                    "«Godta alle» for å gå videre."),
        "check": ("Bare et øyeblikk…",
                  "Bekreft at du er et menneske. Nettstedet må gjennomgå sikkerheten til "
                  "tilkoblingen din før du går videre."),
        "block": ("Melding", "Tilgangen din er blokkert. IP-adressen din er blokkert."),
        "goes_on": "Fant ikke siden: slik glemmer nettet",
        "byline": "Av Anna Eksempel",
        "date": "Publisert 20. august 2026",
        "dateline": "OSLO (ABC) – Bystyret godkjente planen.",
        "story": "Bystyret i den oppdiktede byen stemte om kvelden for den nye havnen ved fjorden.",
    },
    "polish": {
        "name": "Nie znaleziono strony",
        "error": "Strona, której szukasz, została przeniesiona lub usunięta. Sprawdź adres albo "
                 "zacznij od strony głównej.",
        "consent": ("Zanim przejdziesz do Poranek Przykładowy",
                    "My i nasi partnerzy przechowujemy dane, aby serwis działał. Wybierz "
                    "„Zaakceptuj wszystko”, aby przejść dalej."),
        "check": ("Cierpliwości…",
                  "Zweryfikuj, że jesteś człowiekiem. Serwis musi sprawdzić bezpieczeństwo "
                  "połączenia przed przejściem dalej."),
        "block": ("Komunikat",
                  "Twój dostęp został zablokowany. Twój adres IP został zablokowany."),
        "goes_on": "Nie znaleziono strony: jak zapomina sieć",
        "byline": "Autor: Anna Przykład",
        "date": "20 sierpnia 2026",
        "dateline": "WARSZAWA (ABC) – Rada przyjęła plan.",
        "story": "Rada zmyślonego miasta zagłosowała wieczorem za budową nowego portu nad zatoką.",
    },
    "russian": {
        "name": "Страница не найдена",
        "error": "Возможно, она была удалена или перенесена. Проверьте адрес или начните "
                 "с главной страницы нашего издания.",
        "consent": ("Прежде чем перейти к Примерный вестник",
                    "Мы и наши партнёры храним данные, чтобы сайт работал. Нажмите «Принять "
                    "все», чтобы продолжить."),
        "check": ("Один момент…",
                  "Подтвердите, что вы человек. Сайту необходимо проверить безопасность вашего "
                  "подключения."),
        "block": ("Сообщение", "Ваш доступ заблокирован. Ваш IP-адрес заблокирован."),
        "goes_on": "Страница не найдена: как забывает сеть",
        "byline": "Автор: Анна Примерова",
        "date": "20 августа 2026, 15:30",
        "dateline": "МОСКВА (АБВ) – Совет одобрил план.",
        "story": "Совет вымышленного города вечером проголосовал за строительство нового порта.",
    },
    "turkish": {
        "name": "Sayfa bulunamadı",
        "error": "Aradığınız sayfa taşınmış ya da silinmiş. Adresi denetleyin veya ana sayfadan "
                 "yeniden başlayın.",
        "consent": ("Örnek Postası sitesine devam etmeden önce",
                    "Biz ve iş ortaklarımız sitenin çalışması için veri saklarız. Sürdürmek için "
                    "“Tümünü kabul et” düğmesini seçin."),
        "check": ("Bir dakika lütfen…",
                  "İnsan olduğunuzu doğrulayın. Sitenin önce bağlantınızın güvenliğini gözden "
                  "geçirmesi gerekiyor."),
        "block": ("Bilgi", "Erişiminiz engellendi. IP adresiniz engellendi."),
        "goes_on": "Sayfa bulunamadı: Ağ nasıl unutur",
        "byline": "Haber: Ayşe Örnek",
        "date": "20 Ağustos 2026",
        "dateline": "ANKARA (ABC) – Meclis planı onayladı.",
        "story": "Uydurma kentin meclisi akşam saatlerinde yeni liman için olumlu oy kullandı.",
    },
    "japanese": {
        "name": "ページが見つかりません",
        "error": "お探しのページは移動または削除された可能性があります。お手数ですが、トップページ"
                 "からもう一度お探しください。",
        "consent": ("例日新聞 に進む前に",
                    "当社のパートナーと当社は、サイトを動かすためにデータを保存します。続けるには"
                    "「すべて同意」を選んでください。"),
        "check": ("しばらくお待ちください...",
                  "人間であることを確認します。続行する前に、サイトは接続のセキュリティを確認する"
                  "必要があります。"),
        "block": ("お知らせ",
                  "アクセスはブロックされました。お客様のIPアドレスからの利用はできません。"),
        "goes_on": "ページが見つかりません：ウェブはなぜ忘れるのか",
        "byline": "文・山田例子",
        "date": "2026年8月20日 15時30分",
        "dateline": "【ベルリン共同】市議会は計画を承認した。",
        "story": "架空の市の議会は夜、長い討論の末に新しい港の建設計画を賛成多数で可決した。",
    },
    "simplified-chinese": {
        "name": "页面不存在",
        "error": "您访问的页面可能已被删除或更名。请检查网址，或从首页重新开始。",
        "consent": ("继续前往 样例日报 之前",
                    "我们和合作伙伴会保存数据，以便网站正常运行。请选择“全部接受”继续。"),
        "check": ("请稍候…",
                  "请完成以下操作，验证您是真人。继续之前，网站需要先检查您的连接的安全性。"),
        "block": ("提示", "您的访问被拦截。您的IP地址已记录。"),
        "goes_on": "页面不存在：网络如何遗忘",
        "byline": "记者 王小例",
        "date": "2026-08-20 15:30:12",
        "dateline": "样例社柏林8月20日电 市议会批准了计划。",
        "story": "虚构城市的议会当晚经过长时间辩论，以多数票通过了新港口的建设计划，工程明年开始。",
    },
    "traditional-chinese": {
        "name": "找不到頁面",
        "error": "您要找的頁面可能已被移除或更名。請檢查網址，或從首頁重新開始。",
        "consent": ("繼續前往 樣例日報 之前",
                    "我們和合作夥伴會保存資料，讓網站正常運作。請選擇「全部接受」繼續。"),
        "check": ("請稍候...",
                  "請完成以下動作，確認您是人類。網站必須先檢閱您連線的安全性，才能繼續。"),
        "block": ("提示", "您的存取已被封鎖。您的IP位址已記錄。"),
        "goes_on": "找不到頁面：網路如何遺忘",
        "byline": "記者王小例／台北報導",
        "date": "2026/08/20 15:30",
        "dateline": "（樣例社記者王小例柏林20日電）市議會批准了計畫。",
        "story": "虛構城市的議會當晚經過長時間辯論，以多數票通過了新港口的建設計畫，工程明年開始。",
    },
    "korean": {
        "name": "페이지를 찾을 수 없습니다",
        "error": "요청하신 페이지의 주소가 변경되었거나 삭제되었을 수 있습니다. 첫 화면에서 다시 "
                 "시작해 주세요.",
        "consent": ("보기신문으로 이동하기 전에",
                    "저희와 파트너사는 사이트 운영을 위해 데이터를 보관합니다. 계속하려면 ‘모두 "
                    "수락’을 선택하세요."),
        "check": ("잠시만 기다리십시오…",
                  "사람인지 확인하십시오. 계속하기 전에 사이트에서 연결 보안을 검토해야 합니다."),
        "block": ("알림", "접근이 차단되었습니다. 귀하의 IP는 기록되었습니다."),
        "goes_on": "페이지를 찾을 수 없습니다: 웹은 어떻게 잊는가",
        "byline": "홍길동 기자",
        "date": "2026. 8. 20. 15:30",
        "dateline": "(베를린=보기뉴스) 시의회가 계획을 승인했다.",
        "story": "가상의 도시 의회는 저녁에 긴 토론 끝에 새 항구 건설 계획을 찬성 다수로 통과시켰다.",
    },
}
SITE = "The Example Post"
EVERY_LANGUAGE = pytest.mark.parametrize("words", PAGES.values(), ids=PAGES.keys())
WHERE = pytest.mark.parametrize("banner", [BANNER, ""], ids=["in-a-copy", "the-archive-s-own"])


def _held(what, returned, banner):
    """The reason, for a page inside a copy or in place of one."""
    if banner:
        return SAVED.format(what) + COPY_DATE
    return f"archive.is returned {returned}"


@EVERY_LANGUAGE
@WHERE
@pytest.mark.parametrize("title", [
    "{} | " + SITE, "{} - " + SITE, SITE + " | {}", "{}",
], ids=["bar", "dash", "site-first", "alone"])
def test_an_error_page_is_known_in_every_language(words, banner, title):
    page = _page(title.format(words["name"]),
                 f"<h1>{words['name']}</h1><p>{words['error']}</p>", banner)
    what = f"an error page (title: {words['name']})"

    assert _outcome(page) == ("error_page", _held(what, what, banner))


@EVERY_LANGUAGE
def test_an_error_page_titled_by_its_number_is_known_by_what_it_says(words):
    page = _page(f"404 | {SITE}", f"<h1>404</h1><p>{words['error']}</p>")

    assert _outcome(page)[0] == "error_page"


@EVERY_LANGUAGE
@WHERE
def test_a_page_that_asks_for_consent_is_known_in_every_language(words, banner):
    title, text = words["consent"]
    page = _page(title, f"<h1>{title}</h1><p>{text}</p>", banner)
    what = "a page asking for consent to cookies"

    assert _outcome(page) == (
        "error_page", _held(what, f"an error page instead of an article copy: {what}", banner)
    )


@EVERY_LANGUAGE
@WHERE
def test_a_check_page_is_known_in_every_language(words, banner):
    title, text = words["check"]
    what = "a human-check page"
    reason = _held(what, f"{what} instead of an article copy", banner)

    # By two of its phrases, or by its title and the company's name.
    for page in (
        _page("news.example.com", f"<h1>news.example.com</h1><p>{text}</p>", banner),
        _page(title, "<h1>news.example.com</h1><p>Ray ID: 8d2f. Cloudflare</p>", banner),
    ):
        assert _failure(page) == {"status": "human_check", "error": reason}


@EVERY_LANGUAGE
@WHERE
def test_a_block_page_is_known_in_every_language(words, banner):
    title, text = words["block"]
    page = _page(title, f"<h1>{title}</h1><p>{text}</p>", banner)
    what = "a page saying access was blocked"

    assert _outcome(page) == (
        "error_page", _held(what, f"an error page instead of an article copy: {what}", banner)
    )


# Further titles such pages have, with what the reason quotes of each.
TITLES = [
    ("Fehler 404 - Der Morgenbote", "Fehler 404"),
    ("404-Fehler | Der Morgenbote", "404-Fehler"),
    ("Hoppla! Diese Seite konnte nicht gefunden werden.", None),
    ("Die angeforderte Seite wurde nicht gefunden | Der Morgenbote", None),
    ("Zugriff verweigert | Der Morgenbote", "Zugriff verweigert"),
    ("503 - Dienst vorübergehend nicht verfügbar", None),
    ("HTTP Status 404 – Nicht gefunden", "HTTP Status 404 – Nicht gefunden"),
    ("Erreur 404 : page introuvable - Le Matin", "Erreur 404 : page introuvable"),
    ("Oups ! Cette page est introuvable", "Oups ! Cette page est introuvable"),
    ("Page non trouvée – Le Matin", "Page non trouvée"),
    ("Cette page n’existe plus | Le Matin", "Cette page n’existe plus"),
    ("Accès refusé", "Accès refusé"),
    ("Error 404: Página no encontrada - El Diario", "Error 404: Página no encontrada"),
    ("¡Vaya! No se ha podido encontrar esta página", None),
    ("Página no encontrada « El Diario", None),
    ("Acceso denegado | El Diario", "Acceso denegado"),
    ("Erro 404 | Diário", "Erro 404"),
    ("Ops! Página não encontrada - Diário", "Ops! Página não encontrada"),
    ("Acesso negado - Diário", "Acesso negado"),
    ("Errore 404 - Il Mattino", "Errore 404"),
    ("Ops! La pagina richiesta non esiste | Il Mattino", None),
    ("Accesso negato", "Accesso negato"),
    ("404 - Pagina niet gevonden | De Krant", "404 - Pagina niet gevonden"),
    ("Oeps, deze pagina bestaat niet (meer)", None),
    ("Toegang geweigerd - De Krant", "Toegang geweigerd"),
    ("Hoppsan! Sidan kunde inte hittas | Bladet", None),
    ("Åtkomst nekad | Bladet", "Åtkomst nekad"),
    ("Fejl 404: Siden findes ikke - Bladet", "Fejl 404: Siden findes ikke"),
    ("Adgang nægtet", "Adgang nægtet"),
    ("404 – Siden ble ikke funnet – Avisen", "404 – Siden ble ikke funnet"),
    ("Ingen tilgang | Avisen", "Ingen tilgang"),
    ("Błąd 404 - Poranek", "Błąd 404"),
    ("Strona nie została znaleziona | Poranek", "Strona nie została znaleziona"),
    ("Odmowa dostępu", "Odmowa dostępu"),
    ("Ошибка 404. Страница не найдена | Вестник", "Ошибка 404. Страница не найдена"),
    ("Доступ запрещён - Вестник", "Доступ запрещён"),
    ("К сожалению, запрашиваемая вами страница не найдена", None),
    ("404 Hatası - Sayfa Bulunamadı | Posta", "404 Hatası - Sayfa Bulunamadı"),
    ("Erişim engellendi | Posta", "Erişim engellendi"),
    ("404エラー｜例日新聞", "404エラー"),
    ("お探しのページは見つかりませんでした | 例日新聞", None),
    ("【404】ページが見つかりません - 例日新聞", "【404】ページが見つかりません"),
    ("アクセスが拒否されました", "アクセスが拒否されました"),
    ("404错误_样例网", "404错误"),
    ("抱歉，您访问的页面不存在_频道_样例网", "抱歉，您访问的页面不存在"),
    ("找不到您要的网页 - 样例网", "找不到您要的网页"),
    ("拒绝访问", "拒绝访问"),
    ("404 找不到網頁 | 樣例網", "404 找不到網頁"),
    ("很抱歉，您要找的網頁不存在", "很抱歉，您要找的網頁不存在"),
    ("存取被拒", "存取被拒"),
    ("404 오류 | 보기신문", "404 오류"),
    ("존재하지 않는 페이지입니다 - 보기신문", "존재하지 않는 페이지입니다"),
    ("요청하신 페이지를 찾을수 없습니다", "요청하신 페이지를 찾을수 없습니다"),
    ("접근이 거부되었습니다", "접근이 거부되었습니다"),
]
# Two titles of the list are not known, which shows where the rule ends: a quote
# mark as the part between the names, and a bracket that is no status number.
UNKNOWN_TITLES = {"Página no encontrada « El Diario", "Oeps, deze pagina bestaat niet (meer)"}


@pytest.mark.parametrize("title, quoted", TITLES, ids=[title for title, _ in TITLES])
def test_the_titles_such_pages_have_are_known(title, quoted):
    """The page holds its title and nothing more, as a bare server error does."""
    heading = re.split(r" [|–-] (?!.* [|–-] )|[|｜_]", title)[0]
    status, reason = _outcome(_page(title, f"<h1>{heading}</h1>"))

    if title in UNKNOWN_TITLES:
        assert status == "ok"
        return
    assert status == "error_page"
    if quoted:
        assert reason == SAVED.format(f"an error page (title: {quoted})") + COPY_DATE


def _told(title, *paragraphs, more=""):
    """A page whose headline is its title without the site's name."""
    return _page(
        title,
        f"<article><h1>{title.split(' | ')[0]}</h1>"
        + "".join(f"<p>{text}</p>" for text in paragraphs) + f"{more}</article>",
    )


# Pages laid out as the real ones are, where one phrase or a second name for the
# error has to be enough.
MORE_PAGES = {
    "german-search": _told(
        "Seite nicht gefunden | Bote",
        "Leider konnten wir die Seite nicht finden. Vielleicht hilft Ihnen unsere Suche weiter?"),
    "german-old-link": _told(
        "Ups! Seite nicht gefunden",
        "Hier ist leider nichts. Der Link, dem Sie gefolgt sind, ist veraltet oder fehlerhaft."),
    "german-server": _page(
        "503 | Bote",
        "<h1>Dienst nicht verfügbar</h1><p>Der Server ist vorübergehend nicht in der Lage, die "
        "Anfrage zu bearbeiten. Bitte später noch einmal versuchen.</p>"),
    "german-front-page-of": _told(
        "Seite nicht gefunden | Bote",
        'Die gesuchte Seite fehlt. Zurück zur <a href="/">Startseite</a> von Der Bote.'),
    "french-old-link": _told(
        "Page non trouvée | Matin",
        "Le lien que vous avez suivi est peut-être rompu ou la page a été supprimée du site."),
    "french-forbidden": _page(
        "403 Forbidden | Matin",
        "<h1>Accès refusé</h1><p>Vous n’avez pas l’autorisation d’accéder à cette page. "
        "Contactez l’administrateur du site si besoin.</p>"),
    "spanish-forbidden": _told(
        "Acceso denegado | Diario",
        "Usted no tiene permiso para acceder a esta página en este servidor. Vuelva a la portada."),
    "spanish-old-link": _page(
        "Página no encontrada | Diario",
        "<h1>404</h1><p>El enlace que seguiste puede estar roto, o la página pudo haber sido "
        "eliminada del sitio.</p>"),
    "portuguese-old-link": _told(
        "Página não encontrada | Folha",
        "O link que você seguiu pode estar quebrado ou a página pode ter sido removida do site."),
    "italian-second-name": _page(
        "404 | Mattino",
        "<h1>Pagina non trovata</h1><p>Il contenuto potrebbe essere stato spostato, rimosso o il "
        "link potrebbe essere errato. Prova la ricerca.</p>"),
    "italian-front-page-of": _told(
        "Pagina non trovata | Corriere Esempio",
        'La pagina che cerchi non c’è. Torna alla <a href="/">prima pagina</a> di Corriere '
        "Esempio."),
    "dutch": _page(
        "Pagina niet gevonden | Krant",
        "<h1>Oeps!</h1><p>Deze pagina bestaat niet (meer). Mogelijk is de link verouderd of heb "
        "je een typefout gemaakt.</p>"),
    "russian": _page(
        "404 | Вестник",
        "<h1>404</h1><p>Страница не найдена</p><p>Возможно, она была удалена, или вы ошиблись "
        "в адресе при наборе.</p>"),
    "japanese": _page(
        "404 Not Found | 例日新聞",
        "<h1>指定されたページが見つかりません</h1><p>URLに間違いがないか、再度ご確認ください。"
        "ページが移動または削除されている場合もあります。</p>"),
    "japanese-publisher": _told(
        "404 | 例日新聞", "お探しのページは見つかりませんでした。", "編集・発行：例日新聞社"),
    "chinese": _page(
        "您访问的页面不存在 - 样例网",
        "<h1>抱歉，页面无法访问</h1><p>可能因为：网址有错误，请检查地址是否完整或存在多余字符；"
        "网址已失效。</p>"),
    "korean": _page(
        "에러 페이지 | 보기신문",
        "<h1>에러</h1><p>방문하시려는 페이지의 주소가 잘못 입력되었거나, 페이지의 주소가 변경 "
        "혹은 삭제되어 찾을 수 없습니다.</p>"),
    # Titles, sentences and spellings that such pages commonly have.
    "german-called-up": _page(
        "Diese Seite wurde nicht gefunden | Bote",
        "<h1>Ups, da ist etwas schiefgelaufen</h1><p>Die Seite, die Sie aufrufen wollten, ist "
        "nicht mehr verfügbar oder wurde umbenannt.</p>"),
    "spanish-moved": _told(
        "Página no encontrada | Diario",
        "Lo sentimos, la página a la que intenta acceder no existe o ha cambiado de dirección. "
        "Puede volver a la portada."),
    "spanish-not-available": _told(
        "Error 404 | Diario",
        "La página no está disponible. Es posible que el enlace esté roto o que la noticia haya "
        "sido eliminada de nuestro archivo."),
    "spanish-content": _page(
        "404 - No encontrado",
        "<h1>¡Ups!</h1><p>El contenido que buscas no está disponible. Prueba con el buscador o "
        "visita nuestras secciones principales.</p>"),
    "portuguese-typed-address": _told(
        "Página não encontrada | Folha",
        "O endereço digitado não existe ou a página foi removida. Use a busca do site para achar "
        "o que procura."),
    "danish-comma": _told(
        "Siden findes ikke | Bladet",
        "Vi kan desværre ikke finde den side, du leder efter. Prøv at søge i stedet, eller gå "
        "til forsiden."),
    "korean-not-findable": _told(
        "찾을 수 없는 페이지입니다 | 보기신문",
        "요청하신 페이지가 사라졌거나, 잘못된 경로를 이용하셨습니다. 입력하신 주소를 다시 한번 "
        "확인해 주세요."),
    "korean-informal": _told(
        "페이지를 찾을 수 없어요 | 보기신문",
        "요청하신 페이지가 삭제되었거나 주소가 바뀌었어요. 홈으로 돌아가 다시 찾아 주세요."),
    # Some sites set their name as an <h1>, with the day's date under it.
    "german-masthead": _page(
        "Seite nicht gefunden | Der Bote",
        "<h1>Der Bote</h1><p>Samstag, 29. August 2026</p><h2>Seite nicht gefunden</h2>"
        "<p>Die gesuchte Seite wurde verschoben oder gelöscht.</p>"),
    # The time of the visit stands under what the page says, or above it in UTC.
    "german-server-time": _page(
        "403 | Bote",
        "<h1>Zugriff verweigert</h1><p>Sat, 29 Aug 2026 23:16:57 GMT</p><p>Sie haben keine "
        "Berechtigung, auf diese Seite zuzugreifen.</p>"),
    "german-text-size": _page(
        "Seite nicht gefunden | Bote",
        "<h1>Seite nicht gefunden</h1><div><span>Text</span> <button>A</button>"
        "<button>A+</button></div><p>Die gesuchte Seite wurde verschoben oder gelöscht.</p>"),
    "spanish-time": _told(
        "Página no encontrada | Diario", "La página que busca no existe.", "29/08/2026"),
    "chinese-firewall-time": _page(
        "405",
        "<h1>405</h1><p>很抱歉，由于您访问的URL有可能对网站造成安全威胁，您的访问被阻断。</p>"
        "<p>时间：2026-08-29 23:16:57</p>"),
    "english-second-name": _page(
        "404 | The Example Post",
        "<h1>Page not found</h1><p>Our staff has moved many old stories to another part of the "
        "building, so try the search box above.</p>"),
    "english-block-time": _page(
        "Notice",
        "<h1>Sorry, you have been blocked</h1><p>You are unable to access this site.</p>"
        "<p>Time: 2026-08-29 23:16:57</p>"),
}


@pytest.mark.parametrize("page", MORE_PAGES.values(), ids=MORE_PAGES.keys())
def test_more_layouts_of_an_error_page_are_known(page):
    assert _outcome(page)[0] == "error_page"


# --- Stories that carry the same words


# English notices that show what counts as a sign of an article elsewhere: a date
# in plain words, a <time>, a label, and a word that opens a byline in another
# language. Each has the kind of failure it is.
MESSAGE = "<p>Sorry, the page you requested could not be found. Try the search.</p>"
CHECK = "<p>Verify you are human by ticking the box.</p><p>Verifying you are human.</p>"
MASTHEAD = "<h1>The Example Post</h1><div>Saturday, August 29, 2026</div>"
ENGLISH_NOTICES = {
    "masthead": (
        "error_page", f"Page not found | {SITE}", f"{MASTHEAD}<h2>Page not found</h2>{MESSAGE}"),
    "server-time": (
        "error_page", "403 Forbidden",
        "<h1>403 Forbidden</h1><p>Sat, 29 Aug 2026 23:16:57 GMT</p><p>You don't have permission "
        "to access this resource.</p>"),
    "text-size": (
        "error_page", f"Page not found | {SITE}",
        f"<h1>Page not found</h1><div><span>Text:</span> <button>A</button></div>{MESSAGE}"),
    "may-1": (
        "error_page", f"Page not found | {SITE}",
        "<h1>Page not found</h1><p>You may 1) check the address or 2) search the site.</p>"
        "<p>The page you requested could not be found.</p>"),
    "dated-stories-first": (
        "error_page", f"Page not found | {SITE}",
        '<h1>Page not found</h1><ul><li>Aug. 20, 2026 <a href="/s/1">The harbour is built</a>'
        f"</li></ul>{MESSAGE}"),
    "message-in-parts": (
        "error_page", f"Page not found | {SITE}",
        "<h1>Page not found</h1><p>The page <b>you requested</b> could not be found on our site "
        'today.</p><ul><li>Aug. 20, 2026 <a href="/s/1">The harbour is built</a></li></ul>'),
    "a-topic": (
        "error_page", f"Page not found | {SITE}",
        f'<h1>Page not found</h1>{MESSAGE}<ul><li><a href="/t/2">Di Maria</a></li></ul>'),
    "check-masthead": ("human_check", SITE, MASTHEAD + CHECK),
    "check-markup-masthead": (
        "human_check", f"{SITE} - Are you a robot?",
        f'{MASTHEAD}<p>Tick the box to go on.</p><form id="captcha-form"></form>'),
    "check-script-masthead": (
        "human_check", "news.example.com",
        f"{MASTHEAD}<p>Please enable JS and disable any ad blocker</p>"),
    "check-time": (
        "human_check", "Just a moment...",
        '<h1>news.example.com</h1><time datetime="2026-08-29T23:16:57Z">29 Aug</time>' + CHECK),
    "check-signed": (
        "human_check", "One more step",
        f"<article><h1>One more step</h1>{CHECK}<p>By Example Shield</p></article>"),
    "block-signed": (
        "error_page", "Attention Required!",
        "<article><h1>Attention Required!</h1><p>By Example Shield</p><p>Sorry, you have been "
        "blocked.</p><p>You are unable to access this site.</p></article>"),
    "check-topic": (
        "human_check", SITE, f'<h1>{SITE}</h1><a href="/t/2">Di Maria</a>{CHECK}'),
    "block-masthead": (
        "error_page", SITE,
        f"{MASTHEAD}<p>Sorry, you have been blocked.</p><p>You are unable to access this site.</p>"),
    # Without spaces the sentence is one word to the rule for English titles.
    "japanese-text": (
        "error_page", "404 | 例日新聞", "<h1>404</h1><p>記事はもう読めません。</p>"),
}


@pytest.mark.parametrize(
    "status, title, content", ENGLISH_NOTICES.values(), ids=ENGLISH_NOTICES.keys()
)
@WHERE
def test_no_sign_of_another_language_spares_an_english_notice(status, title, content, banner):
    assert _outcome(_page(title, content, banner))[0] == status


QUOTES = (
    "<p>“Verify you are human,” says the screen. “Checking your browser,” it adds. Another reads "
    "“Sorry, you have been blocked”, and under it “You are unable to access this site.”</p>"
)


def _desk_story(sentences):
    told = "<p>The clerk of the invented town reads one more letter aloud and files it.</p>"
    return _page(
        f"A Day at the Desk | {SITE}",
        f"<article><h1>A Day at the Desk</h1>{QUOTES}{told * sentences}</article>",
    )


def test_a_story_longer_than_two_notices_can_quote_a_check_page_and_a_block_page():
    assert _outcome(_desk_story(24)) == ("ok", None)
    assert _outcome(_desk_story(5))[0] == "human_check"


FORM = '<form class="g-recaptcha"></form>'
# Unsigned, undated and short, under a headline that is such a page's title or
# beside a comment form with a check, in words that come close to the phrases.
CLOSE_STORIES = {
    "german-files": _told(
        "Zugriff verweigert | Bote",
        "Die Beamten haben keine Berechtigung, die Akten zu lesen, sagte die erfundene Behörde."),
    "german-chat": _told(
        "Blockiert im Chat | Bote",
        "Viele fragen: „Warum wurde ich blockiert?“ Der erfundene Dienst zeigt nur: „Sie wurden "
        "blockiert.“ Mehr verrät er nicht."),
    "german-attack": _told(
        "Angriff auf die Stadt | Bote",
        "Um sich vor Online-Angriffen zu schützen, trennte die Stadt das Netz. Der Rechner bekam "
        "zu viele Anfragen."),
    "german-word": _told(
        "Fehler | Bote",
        "Wer nie einen macht, hat nie etwas gewagt, schreibt die erfundene Kolumnistin."),
    "french-police": _told(
        "Accès interdit | Matin",
        "Rien n’a été trouvé à cet endroit, a dit la police de la ville imaginaire dans la nuit."),
    "spanish-press": _told(
        "Acceso denegado | Diario",
        "La prensa no tiene permiso para entrar en la sala, dijo el portavoz del tribunal."),
    "spanish-ship": _told(
        "Acceso denegado | Diario",
        "El barco no se ha podido encontrar pese a la búsqueda de tres días en la bahía."),
    "spanish-company": _told(
        "Un momento… | Diario",
        "El consejo usa Cloudflare, dijo el portavoz inventado, y la web volverá mañana."),
    "portuguese": _told(
        "Acesso negado | Diário",
        "O museu não tem autorização para abrir as salas novas, disse a diretora na cidade."),
    "italian": _told(
        "Accesso negato | Mattino",
        "Nella villa non è stato trovato nulla, ha detto la polizia della città inventata."),
    "dutch": _told(
        "Toegang geweigerd | Krant",
        "De ploeg kreeg geen toestemming om de haven binnen te varen, zei de verzonnen reder."),
    "swedish": _told(
        "Åtkomst nekad | Bladet",
        "Gruppen saknar behörighet och får vänta, sade den påhittade myndigheten till tidningen."),
    "danish": _told(
        "Adgang nægtet | Bladet",
        "Holdet fik ikke tilladelse til at sejle ind i havnen, sagde den opdigtede reder."),
    "norwegian": _told(
        "Ingen tilgang | Avisen",
        "Laget fikk ikke tillatelse til å seile inn i havnen, sa den oppdiktede rederen."),
    "polish": _told(
        "Odmowa dostępu | Poranek",
        "Nikt nie spodziewał się ataku z takiej strony, powiedział zmyślony burmistrz."),
    "polish-form": _told(
        "Sieci | Poranek",
        "Warto sprawdzić bezpieczeństwo połączenia w kawiarni, radzi ekspert.", more=FORM),
    "russian": _told(
        "Доступ запрещён | Вестник",
        "Картина исчезла из зала: она была удалена ночью по решению вымышленного совета."),
    "turkish": _told(
        "Erişim engellendi | Posta",
        "Eski levhalar silinmiş veya boyanmış, dedi uydurma kentin müze müdürü gazetecilere."),
    "turkish-form": _told(
        "Ağlar | Posta",
        "Uzman, bağlantınızın güvenliğini artırmanın yollarını anlattı.", more=FORM),
    "japanese": _told(
        "アクセス禁止 | 例日新聞",
        "投稿は削除された可能性があると架空の市は説明し、映画館も公開を終了したと発表した。"),
    "japanese-network": _told(
        "通信の話題 | 例日新聞",
        "架空の国で交流サイトへのアクセスが制限されています。動画の配信もブロックされました。"),
    "japanese-form": _told(
        "新しい身分証 | 例日新聞",
        "人間であることを証明する技術が話題だ。架空の会社が開発した。", more=FORM),
    "simplified-chinese": _told(
        "禁止访问 | 样例网",
        "这段视频可能已被删除，虚构城市的发言人说，记录中没有访问权限的说明，调查还在继续。"),
    "traditional-chinese": _told(
        "禁止存取 | 樣例網",
        "這段影片可能已被移除，虛構城市的發言人說，調查仍在繼續，市府將於下週說明經過。"),
    "korean": _told(
        "접근 금지 | 보기신문",
        "계획은 변경되었거나 취소됐다고 가상의 시가 밝혔다. 주민은 접근 권한이 없다는 답만 "
        "들었다고 했다."),
    "korean-server": _told(
        "해킹 소식 | 보기신문",
        "비정상적인 접근이 감지돼 서버가 차단되었습니다. 회사는 보안 정책에 따라 조사하고 있다."),
    "korean-form": _told(
        "연결 보안 | 보기신문",
        "전문가는 연결 보안을 강화해야 한다고 말했다. 가상의 도시가 새 망을 연다.", more=FORM),
    # Plain speech under a headline that is also an error page's title.
    "german-trails": _told(
        "Zugang verboten | Bote",
        "Zwei Wege am erfundenen See sind nach dem Sturm nicht mehr sicher. Sie wurden gesperrt, "
        "wie die Gemeinde am Abend mitteilte."),
    "german-dig": _told(
        "Nicht gefunden | Bote",
        "Drei Tage lang gruben die Forscher im erfundenen Tal. An dieser Stelle wurde nichts "
        "gefunden, nun ziehen sie weiter nach Norden."),
    "german-outage": _told(
        "Server nicht erreichbar | Bote",
        "Der Server ist vorübergehend abgeschaltet, teilte die erfundene Stadt mit. Anträge "
        "nimmt sie bis Freitag nur auf Papier an."),
    "german-shop": _told(
        "Artikel nicht verfügbar | Bote",
        "In drei von vier Läden fehlte der gesuchte Artikel, ergab ein Test der erfundenen "
        "Verbraucherzentrale."),
    "german-blocked": _told(
        "Zugriff verweigert | Bote",
        "„Warum wurde ich blockiert?“, fragt die erfundene Kundin seit Wochen. Eine Antwort bekam "
        "sie von dem Netzwerk bis heute nicht."),
    "french-guard": _told(
        "Accès interdit | Matin",
        "« Vous n’êtes pas autorisé à entrer », répète le gardien du musée imaginaire. Les "
        "visiteurs avaient acheté leurs billets en juin."),
    "french-search": _told(
        "Introuvable | Matin",
        "Rien n’a été trouvé à cette adresse, a dit la police de la ville imaginaire. Les "
        "recherches reprennent demain au bord du lac."),
    "french-outage": _told(
        "Service indisponible | Matin",
        "Le serveur est temporairement à l’arrêt, a indiqué la mairie de la ville imaginaire. "
        "Les demandes se font sur papier."),
    "spanish-search": _told(
        "No encontrado | Diario",
        "La policía no ha encontrado nada en esta ubicación, dijo el portavoz inventado. La "
        "búsqueda del barco sigue el lunes."),
    "spanish-appeal": _told(
        "Acceso denegado | Diario",
        "El tribunal inventado rechazó el recurso solicitado por los vecinos, que querían una "
        "página que busca explicar el plan."),
    "portuguese-search": _told(
        "Não encontrado | Diário",
        "Parece que nada foi encontrado nas buscas de ontem, disse a polícia da cidade "
        "inventada, que volta ao lago na segunda."),
    "italian-guard": _told(
        "Accesso negato | Mattino",
        "«Non hai il permesso», le ha detto la guardia del museo inventato. La visitatrice aveva "
        "comprato il biglietto due mesi fa."),
    "dutch-search": _told(
        "Niet gevonden | Krant",
        "Er is niets gevonden op deze plek, zei de verzonnen politie. De zoektocht naar de boot "
        "gaat maandag verder bij het meer."),
    "norwegian-since": _told(
        "Ingen tilgang | Avisen",
        "Avtalen som ble inngått for ti år siden er ikke lenger gyldig, sa den oppdiktede "
        "ordføreren til de frammøtte på torget."),
    "polish-party": _told(
        "Odmowa dostępu | Poranek",
        "Sąd uznał, że strona mogła zostać wprowadzona w błąd, i odesłał sprawę zmyślonego muzeum "
        "do urzędu."),
    "polish-guard": _told(
        "Odmowa dostępu | Poranek",
        "„Nie masz uprawnień”, usłyszała od strażnika zmyślonego muzeum. Bilet kupiła dwa miesiące "
        "wcześniej i czekała przed bramą."),
    "russian-guard": _told(
        "Доступ запрещён | Вестник",
        "«У вас нет прав», — сказал охранник вымышленного музея. Посетители купили билеты ещё "
        "в июне и ждали у ворот два часа."),
    "russian-courier": _told(
        "Ошибка | Вестник",
        "Ошибка в адресе стоила курьеру вымышленной службы целого дня: посылку ждали на другом "
        "конце города."),
    "turkish-signs": _told(
        "Erişim engellendi | Posta",
        "Uydurma kentte eski levhalar taşınmış veya kaldırılmış, köprüye giden yol da iki gündür "
        "kapalı tutuluyor."),
    "japanese-bridge": _told(
        "アクセス禁止 | 例日新聞",
        "架空の島へ続く橋は、嵐のあと通行止めになった。島の宿の予約サイトも市の判断で"
        "ブロックされました。住民は船で行き来している。"),
    "japanese-intruder": _told(
        "アクセス禁止 | 例日新聞",
        "架空の市の倉庫に不正にアクセスしようとしている人物がいると通報があり、市が指定した記事や"
        "記録が移動または削除された疑いも出ている。"),
    "simplified-chinese-parcel": _told(
        "禁止访问 | 样例网",
        "快递员在虚构城市的门口核对地址是否正确，保安只说“你没有权限，你要找的人不在”，他等了"
        "两个小时才离开。"),
    "traditional-chinese-guard": _told(
        "禁止存取 | 樣例網",
        "「你沒有權限」，虛構博物館的警衛對她說。她兩個月前就買了票，在門口等了兩個小時，"
        "最後只好離開。"),
    "korean-road": _told(
        "접근 금지 | 보기신문",
        "산사태로 가상의 마을 입구 도로가 차단되었습니다. 주민 서른 명은 학교 강당으로 옮겨 밤을 "
        "보냈습니다."),
    "korean-records": _told(
        "접근 금지 | 보기신문",
        "가상의 시청 기록이 변경 또는 삭제된 정황이 나왔다. 자료실은 일시적으로 이용할 수 없고, "
        "조사는 다음 주에 끝난다."),
    # Two names without a number are two headlines.
    "german-two-names": _page(
        "Zugang verboten | Bote",
        "<h1>Nicht gefunden</h1><p>Drei Tage lang suchten die Leute der erfundenen Stadt nach dem "
        "Schlüssel zum alten Turm.</p>"),
    # A headline that an error page also uses as a sentence.
    "danish-headline": _told(
        "Siden findes ikke | Bladet",
        "Den opdigtede forfatter skrev om et leksikon, hvor et helt blad mangler, og ingen har "
        "opdaget det i hundrede år."),
    "french-headline": _told(
        "Cette page n’existe plus | Matin",
        "Le musée imaginaire montre des sites disparus, dont le premier journal en ligne de la "
        "ville, fermé il y a vingt ans."),
    # Blocked sites and hacked companies, as the news tells of them.
    "korean-hack": _told(
        "통신사 해킹 | 보기신문",
        "회사는 비정상적인 접근이 감지됐고 공격자가 사용자의 IP 주소를 노렸다고 밝혔다. 시의회는 "
        "다음 달 대책을 논의한다."),
    "japanese-censorship": _told(
        "架空の国、交流サイトを遮断 | 例日新聞",
        "多くのサービスが政府の指示でブロックされました。専門家は、あなたのIPアドレスから国が"
        "分かると説明する。議会では野党が説明を求めた。"),
    "simplified-chinese-shop": _told(
        "网店为何被误判 | 样例网",
        "虚构城市的店主只看到一行字：“您的访问过于频繁。”客服告诉他，系统会记录您的IP地址，并按"
        "次数自动判断。"),
    # Signed or dated in other ways, and quoting the page.
    "japanese-portal-date": _told(
        "アクセス禁止 | 例日新聞", "8/20(木) 15:30配信",
        "「お探しのページ」という展覧会が架空の市で開かれている。"),
    "german-no-heading": _page(
        "Zugriff verweigert | Bote",
        "<div>Zugriff verweigert</div><div>Von Anna Beispiel</div>"
        "<p>„Die gesuchte Seite“, steht auf dem Schild vor dem Amt.</p>"),
    "german-masthead-byline": _page(
        "Zugriff verweigert | Bote",
        "<h1>Bote</h1><p>Samstag, 29. August 2026</p><h2>Zugriff verweigert</h2>"
        "<p>20. August 2026</p><p>„Die gesuchte Seite“, steht auf dem Schild vor dem Amt.</p>"),
    "german-subheading": _told(
        "404 | Bote", "Eine Ausstellung zeigt verlorene Seiten",
        "Von Anna Beispiel und Max Muster", "„Die gesuchte Seite“, steht da."),
    "german-late-date": _told(
        "Zugriff verweigert | Bote", "Der Film zeigt eine Behörde.",
        "20. August 2026, 14:30 Uhr", "„Keine Berechtigung, um auf diese Akten zuzugreifen“."),
    "italian-lower-case": _told(
        "404 | Mattino", '<span>di</span> <a href="/by/one">Anna Esempio</a>',
        "«La pagina che cerchi» è il titolo della mostra."),
    "japanese-label": _told(
        "アクセス禁止 | 例日新聞", "文・山田例子",
        "「お探しのページ」という展覧会が開かれている。"),
    "simplified-chinese-label": _told(
        "禁止访问 | 样例网", "<span>作者</span> <span>王小例</span>",
        "“您访问的页面”是虚构城市一个展览的名字。"),
    "korean-linked-reporter": _told(
        "접근 금지 | 보기신문", '<a href="/by/one">홍길동 기자</a>',
        "‘요청하신 페이지’라는 제목의 전시가 열린다."),
}


@pytest.mark.parametrize("page", CLOSE_STORIES.values(), ids=CLOSE_STORIES.keys())
def test_a_story_in_words_close_to_a_notice_s_comes_through(page):
    assert _outcome(page) == ("ok", None)


@pytest.mark.parametrize("name, value", [
    ("author", "Anna Beispiel"), ("article:published_time", "2026-08-20T15:30:00Z"),
])
def test_an_author_or_a_date_in_the_page_s_details_is_enough(name, value):
    page = _page(
        "Zugriff verweigert | Bote",
        "<article><h1>Zugriff verweigert</h1><p>„Die gesuchte Seite“, steht auf dem Schild vor dem "
        "erfundenen Amt.</p></article>", "")
    details = f'<meta property="{name}" name="{name}" content="{value}"></head>'.encode()

    assert _outcome(page)[0] == "error_page"
    assert _outcome(page.replace(b"</head>", details)) == ("ok", None)


def _quotes(words):
    """What a story about such pages says, with every kind of their wording."""
    return "".join(
        f"<p>„{text}“</p>"
        for text in (words["error"], words["consent"][1], words["check"][1], words["block"][1])
    )


def _signs(words):
    linked = words["byline"].rsplit(" ", 2)
    name = f'<a href="https://news.example.com/by/one">{" ".join(linked[1:])}</a>'
    return {
        "byline": f"<p>{words['byline']}</p>",
        "linked-byline": f"<p>{linked[0]} {name}</p>",
        "date": f"<p>{words['date']}</p>",
        "dateline": f"<p>{words['dateline']} {words['story']}</p>",
        "time": '<time datetime="2026-08-20">20.8.</time>',
    }


@EVERY_LANGUAGE
@pytest.mark.parametrize("sign", ["byline", "linked-byline", "date", "dateline", "time"])
def test_one_sign_of_an_article_is_enough_whatever_it_quotes(words, sign):
    for headline in (
        words["goes_on"], words["name"], "404", words["consent"][0], words["check"][0],
    ):
        page = _page(
            f"{headline} | {SITE}",
            f"<article><h1>{headline}</h1>{_signs(words)[sign]}{_quotes(words)}</article>",
        )
        assert _outcome(page) == ("ok", None), headline


@EVERY_LANGUAGE
@pytest.mark.parametrize("kind", ["check", "block"])
def test_a_date_after_the_quote_of_a_check_page_is_a_sign_too(words, kind):
    page = _page(
        f"{words['goes_on']} | {SITE}",
        f"<article><h1>{words['goes_on']}</h1><p>{words[kind][1]}</p><p>{words['date']}</p>"
        f"<p>{words['story']}</p></article>",
    )

    assert _outcome(page) == ("ok", None)


@EVERY_LANGUAGE
@pytest.mark.parametrize("kind", ["check", "block"])
@pytest.mark.parametrize("sign", ["byline", "date", "time"])
def test_a_sign_above_the_headline_spares_a_story_that_quotes_a_check_page(words, kind, sign):
    page = _page(
        f"{words['goes_on']} | {SITE}",
        f"{_signs(words)[sign]}<h1>{words['goes_on']}</h1><p>„{words[kind][1]}“</p>",
    )

    assert _outcome(page) == ("ok", None)
    assert _outcome(page.replace(_signs(words)[sign].encode(), b""))[0] != "ok"


@pytest.mark.parametrize("title, text", [
    ("Fehler 404 | Web-Glossar", "Der Fehler 404 ist ein Statuscode. Er sagt, dass der Server die "
     "angeforderte Seite nicht kennt."),
    ("Erreur HTTP 403 — L’Encyclopédie d’exemple", "HTTP 403 est un code d’erreur qui signifie que "
     "l’accès à la ressource demandée est refusé par le serveur."),
    ("404エラー | 用語集", "404エラーとは、指定されたページがサーバーにないことを示すコードです。"),
    ("404错误 | 网络词典", "404错误表示服务器找不到您请求的页面。常见原因是链接过期。"),
], ids=["german", "french", "japanese", "chinese"])
def test_a_glossary_s_entry_on_an_error_comes_through(title, text):
    headline = re.split(r" [|—] ", title)[0]

    assert _outcome(_page(title, f"<h1>{headline}</h1><p>{text}</p>")) == ("ok", None)


@pytest.mark.parametrize("term", [
    '<a href="https://de.example.org/http">Fehler 404</a>', "<strong>Fehler 404</strong>",
    "„Fehler 404“", "»Fehler 404«",
], ids=["link", "bold", "quoted", "quoted-another-way"])
def test_the_entry_s_term_can_be_a_link_or_in_quotation_marks(term):
    page = _page("Fehler 404 | Web-Glossar", f"<h1>Fehler 404</h1><p>Der {term} ist ein "
                 "Statuscode. Er sagt, dass der Server die angeforderte Seite nicht kennt.</p>")

    assert _outcome(page) == ("ok", None)


@EVERY_LANGUAGE
def test_a_headline_that_goes_on_is_never_a_notice_s_title(words):
    page = _page(words["goes_on"], f"<h1>404</h1><p>{words['error']}</p>")

    assert _outcome(page) == ("ok", None)


@EVERY_LANGUAGE
def test_a_story_with_none_of_the_wording_comes_through(words):
    """Unsigned, undated, and one sentence long, under a notice's own title."""
    # The rule for English titles takes a sentence without spaces for one word.
    number = ["404"] if " " in words["story"] else []
    for headline in (words["name"], *number, words["consent"][0], words["check"][0]):
        page = _page(
            f"{headline} | {SITE}",
            f"<article><h1>{headline}</h1><p>{words['story']}</p></article>",
        )
        assert _outcome(page) == ("ok", None), headline


@EVERY_LANGUAGE
def test_a_long_story_comes_through(words):
    page = _page(
        f"{words['name']} | {SITE}",
        f"<article><h1>{words['name']}</h1><p>{words['error']}</p>"
        + f"<p>{words['story']}</p>" * 16 + "</article>",
    )

    assert _outcome(page) == ("ok", None)


@EVERY_LANGUAGE
def test_one_phrase_of_a_check_page_or_a_block_page_is_not_enough(words):
    for kind in ("check", "block"):
        sentence = re.split(r"(?<=[.。])", words[kind][1])[0]
        page = _page("A Story", f"<h1>A Story</h1><p>{sentence}</p><p>{words['story']}</p>")
        assert _outcome(page) == ("ok", None), kind


@EVERY_LANGUAGE
def test_a_check_in_a_comment_form_is_not_a_check_page(words):
    sentence = re.split(r"(?<=[.。])", words["check"][1])[0]
    page = _page(
        "A Story", f"<h1>A Story</h1><p>{words['story']}</p>"
        f'<form class="g-recaptcha"><p>{sentence}</p></form>')

    assert _outcome(page) == ("ok", None)


@EVERY_LANGUAGE
def test_a_story_longer_than_a_notice_can_quote_every_phrase(words):
    """No byline and no date, at a third of what the rule for English allows."""
    story = f"<p>{words['story']}</p>" * (12 if " " in words["story"] else 8)
    page = _page("A Story", f"<h1>A Story</h1>{_quotes(words)}{story}")

    assert len(re.sub("<[^>]+>", "", page.decode())) < 4096 / 2
    assert _outcome(page) == ("ok", None)


def test_phrases_of_two_languages_do_not_add_up():
    page = _page(
        "news.example.com",
        "<h1>news.example.com</h1><p>Bestätigen Sie, dass Sie ein Mensch sind.</p>"
        "<p>Vérifiez que vous êtes humain.</p>")

    assert _outcome(page) == ("ok", None)


def test_a_waiting_page_s_title_needs_the_company_s_name():
    page = _page("Un momento…", "<h1>Un momento</h1><p>Una historia breve de un pueblo.</p>")

    assert _outcome(page) == ("ok", None)


@pytest.mark.parametrize("dots, status", [("", "ok"), ("…", "human_check"), ("...", "human_check")])
def test_a_waiting_page_s_title_ends_in_three_dots(dots, status):
    page = _page(
        f"Just a moment{dots}",
        "<h1>Just a moment</h1><p>The mayor of the invented town waited an hour for a page that "
        "Cloudflare held back.</p>")

    assert _outcome(page)[0] == status


# --- Spelling


def _wide(text):
    return "".join(
        chr(ord(letter) + 0xFEE0) if "!" <= letter <= "~" else letter for letter in text
    )


@pytest.mark.parametrize("title", [
    "SEITE NICHT GEFUNDEN | DER MORGENBOTE",
    "Pa\u00adge introu\u00advable | Le Matin",
    unicodedata.normalize("NFD", "Página não encontrada | Diário"),
    "PAGINA NO ENCONTRADA | EL DIARIO",
    "\u200fPágina no encontrada\u200e | El Diario",
    "SAYFA BULUNAMADI | POSTA",
    "Sayfa bulunamadi | Posta",
    "ERİŞİM ENGELLENDİ | POSTA",
    "Strona nie zostala znaleziona | Poranek",
    "STRANICA | 404",
    "ДОСТУП ЗАПРЕЩЕН | ВЕСТНИК",
    _wide("404") + "　ページが見つかりません　｜　例日新聞",
    unicodedata.normalize("NFD", "ページが見つかりません｜例日新聞"),
    unicodedata.normalize("NFD", "페이지를 찾을 수 없습니다 | 보기신문"),
    "ﾍﾟｰｼﾞが見つかりません | 例日新聞",
    _wide("Error 404") + "｜样例网",
], ids=str)
def test_spelling_makes_no_difference(title):
    heading = re.split("[|｜]", title)[0]

    assert _outcome(_page(title, f"<h1>{heading}</h1>"))[0] == "error_page"


@pytest.mark.parametrize("one, other", [
    ("STRASSE", "straße"), ("STRAẞE", "Straße"), ("DIŞ", "dış"), ("İÇ", "iç"), ("ISI", "ısı"),
    ("Œuvre", "oeuvre"), ("Łódź", "lodz"), ("Køb", "KOB"), ("ё", "е"), ("ガ", "カ\u3099"),
    ("Google に", "Googleに"), ("l’été", "l'ete"), ("ＡＢＣ：１", "abc:1"),
])
def test_two_spellings_of_one_word_fold_to_one_form(one, other):
    assert article2md_extract._folded(one) == article2md_extract._folded(other)


def test_a_byline_and_a_date_are_known_in_any_spelling():
    for sign in (
        "VON ANNA BEISPIEL", "von Anna Beispiel", "Von&nbsp;Anna Beispiel",
        unicodedata.normalize("NFD", "Par Édith Exemple"), "Par \u200eAnne Exemple",
        "DI ANNA ESEMPIO", "Von <b>Anna Beispiel</b>", "20.08.2026", "20/08/2026", "2026-08-20",
        _wide("2026") + "年" + _wide("8") + "月" + _wide("20") + "日", "1er août 2026",
        "20 AĞUSTOS 2026", "20 АВГУСТА 2026", "Aug. 20, 2026", "8/20(木) 15:30",
        "Autor <b>Anna Beispiel</b>", "20.08.2026 15:30",
    ):
        page = _page(
            f"Seite nicht gefunden | {SITE}",
            f"<h1>Seite nicht gefunden</h1><p>{sign}</p><p>{PAGES['german']['error']}</p>",
        )
        assert _outcome(page) == ("ok", None), sign


# --- What must not pass for a sign of an article


@pytest.mark.parametrize("extra", [
    "<p>Von hier aus geht es zurück.</p>",
    "<p>Por favor, vuelve a la portada.</p>",
    '<p><a href="/s/1">Par Pacific buys a refinery in an invented town</a></p>',
    '<p><a href="/s/2">Von Miller returns to the invented league</a></p>',
    "<p>Ray ID: 7a1b 2026-08-29 23:16:57 UTC</p>",
    "<p>Apache/2.4.41 (Ubuntu) 192.0.2.10</p>",
    '<ul><li>20. August 2026 <a href="/s/3">Der Hafen wird gebaut</a></li></ul>',
    '<ul><li><a href="/s/4">20.08.2026 Der Hafen wird gebaut</a></li></ul>',
], ids=["von-hier", "por-favor", "a-company", "a-player", "a-server-s-time", "a-version",
        "a-dated-story", "a-dated-link"])
def test_what_an_error_page_shows_besides_is_no_byline_and_no_date(extra):
    page = _page(
        f"Seite nicht gefunden | {SITE}",
        f"<h1>Seite nicht gefunden</h1><p>{PAGES['german']['error']}</p>{extra}",
    )

    assert _outcome(page)[0] == "error_page"


@pytest.mark.parametrize("extra", [
    '<p><a href="/s/4">20.08.2026 Der Hafen wird gebaut</a></p>',
    "<p>Unsere Leute haben im ganzen Haus und im Hafen gesucht und dann noch einmal im alten "
    "Archiv, zuletzt am 20. August 2026.</p>",
    "<p>Unsere Leute haben im ganzen Haus und im Hafen gesucht und dann noch einmal im alten "
    "Archiv nebenan, mit 記者 Beispiel.</p>",
    "<p>Text</p>", "<p>Sat, 29 Aug 2026 23:16:57 GMT</p>", "<p>Stand: Aug 29, 2026 23:16 UTC</p>",
    "<p>29.08.2026 23:16 UTC</p>", "<p>2026-08-29T23:16:57Z</p>",
    "<noscript>Von Anna Beispiel</noscript>",
], ids=["a-dated-link", "a-late-date", "a-late-reporter", "a-button-s-label", "a-server-s-time",
        "months-first", "in-numbers", "year-first", "text-that-is-not-shown"])
def test_nor_does_what_stands_before_the_message(extra):
    page = _page(
        f"Seite nicht gefunden | {SITE}",
        f"<h1>Seite nicht gefunden</h1>{extra}<p>{PAGES['german']['error']}</p>",
    )

    assert _outcome(page)[0] == "error_page"


def test_only_the_first_of_the_lower_headings_is_a_headline():
    page = _page(
        f"Seite nicht gefunden | {SITE}",
        f"<h2>Seite nicht gefunden</h2><p>{PAGES['german']['error']}</p>"
        + f"<p>{PAGES['german']['story']}</p>" * 7
        + "<h2>Aus dem Rat</h2><p>20. August 2026</p>",
    )

    assert _outcome(page)[0] == "error_page"


def test_a_long_name_beside_the_error_is_a_headline():
    headline = "Wie eine kleine Stadt in einem erfundenen Land ihre eigene Seite verlor"
    page = _page(
        f"Fehler 404 - {headline}", f"<h1>404</h1><p>{PAGES['german']['error']}</p>")

    assert _outcome(page) == ("ok", None)


def test_cloudflare_s_own_time_does_not_date_its_error_page():
    page = _page(
        "news.example.com | 522: Connection timed out",
        "<h1>Connection timed out</h1><p>2026-08-29 23:16:57 UTC</p><p>The connection to the "
        "origin web server timed out.</p>",
    )

    assert _outcome(page)[0] == "error_page"


def test_the_banner_s_date_does_not_date_the_page_inside_a_copy():
    """A check page often has no <h1>, and the archive's frame has a heading and
    a time of its own above it."""
    title, text = PAGES["german"]["check"]
    frame = (
        '<div><h2>news.example.com</h2><time datetime="2026-08-29T23:16:57Z">29 Aug 2026'
        "</time></div>"
    )

    assert _failure(_page(title, f"<p>{text}</p>", frame + BANNER))["status"] == "human_check"


# --- Requests for consent as long as the large sites' own


LONG_CONSENT = {
    "english": ("Before you continue to Example", (
        "We use cookies and data to run the service.", "Choose “Accept all” or “Reject all”.",
        "Personalized ads depend on your settings.")),
    "german": ("Bevor Sie zu Example weitergehen", (
        "Wir verwenden Cookies und Daten für den Betrieb.",
        "Wählen Sie „Alle akzeptieren“ oder „Alle ablehnen“.",
        "Personalisierte Werbung hängt von Ihren Einstellungen ab.")),
    "french": ("Avant d'accéder à Example", (
        "Nous utilisons des cookies et d'autres données pour le service.",
        "Choisissez « Tout accepter » ou « Tout refuser ».",
        "Les annonces personnalisées dépendent de vos réglages.")),
    "japanese": ("Example に進む前に", (
        "Cookie とデータを次の目的で使用します。", "「すべて同意」か「すべて拒否」を選びます。",
        "広告のパーソナライズは設定によります。")),
}


@pytest.mark.parametrize("language", LONG_CONSENT)
def test_a_long_request_for_consent_needs_more_of_its_phrases(language):
    title, sentences = LONG_CONSENT[language]
    filler = f"<p>{PAGES.get(language, PAGES['german'])['story']}</p>" * 13
    full = "".join(f"<p>{sentence}</p>" for sentence in sentences)

    assert _outcome(_page(title, f"<h1>{title}</h1>{full}{filler}")) == (
        "error_page", SAVED.format("a page asking for consent to cookies") + COPY_DATE
    )
    # Two phrases are enough for a short page alone, and no page may run on.
    assert _outcome(
        _page(title, f"<h1>{title}</h1><p>{sentences[1]}</p>{filler}")
    ) == ("ok", None)
    assert _outcome(_page(title, f"<h1>{title}</h1>{full}{filler * 3}")) == ("ok", None)


# --- Pages that cost time


def test_no_page_is_looked_at_below_every_one_of_many_headings():
    tree = lxml_html.fromstring("<body>" + "<h1>a b</h1>" * 400 + "</body>")

    assert len(article2md_extract._headlines(tree, "")) == 5


@pytest.mark.parametrize("title", [
    f"Seite nicht gefunden | {SITE}", "Seite nicht gefunden" + "\u0301" * 4000,
], ids=["long-text", "long-title"])
def test_a_page_too_long_to_be_a_notice_is_not_searched(title, monkeypatch):
    def unwanted(*args):
        raise AssertionError("the search costs time on every article")

    monkeypatch.setattr(article2md_extract, "_notice_tables", unwanted)
    monkeypatch.setattr(article2md_extract, "_own_texts", unwanted)
    body = f"{PAGES['german']['story']}\n\n" * (70 if len(title) < 100 else 1)

    assert article2md_extract._notice_page_elsewhere(None, title, body) is None


# --- The reason and the tables


@pytest.mark.parametrize("copy", [COPY, CODED_COPY], ids=["dated", "coded"])
@pytest.mark.parametrize("title", [
    *(f"{words['name']} | {SITE}" for words in PAGES.values()),
    "Die angeforderte Seite wurde nicht gefunden | Der Morgenbote",
    "404｜申し訳ございませんが、ご指定のページは見つかりませんでした。申し訳ございません",
    "申し訳ございませんが、申し訳ございませんが、ご指定のページは見つかりませんでした",
    "\u202eSeite nicht gefunden\u202c | Der Morgenbote",
], ids=str)
def test_a_reason_is_one_short_line_that_quotes_the_title(title, copy):
    heading = re.split("[|]", title)[0]
    reason = _failure(_page(title, f"<h1>{heading}</h1>"), copy)["error"]

    assert len(reason) <= 160 and "\n" not in reason and "example.com" not in reason
    assert reason.isprintable()
    assert re.search(r"\(title: [^)…]{3,33}…?\)", reason)


COUNTED = ("consent_text", "check_text", "block_text")


@pytest.mark.parametrize("field", COUNTED)
def test_no_phrase_of_a_counted_list_holds_another_of_its_language(field):
    """Two phrases are asked for, so one piece of text must not count as two."""
    for phrases in getattr(article2md_extract._notice_tables(), field):
        assert not [
            (inner, outer)
            for place, one in enumerate(phrases) for inner in one
            for other_place, other in enumerate(phrases) for outer in other
            if place != other_place and inner in outer
        ]


def test_the_plain_title_is_no_phrase_of_an_error_page():
    """Every story about such pages quotes it."""
    tables = article2md_extract._notice_tables()
    for words in PAGES.values():
        plain = article2md_extract._folded(words["name"])
        assert article2md_extract._most_said(plain, tables.error_text) == 0


def test_every_language_has_every_kind_of_wording():
    for wording in article2md_notices.OTHER_LANGUAGES:
        missing = [
            field for field in ("fault", "sorry", "error_titles", "error_text", "consent_titles",
                                "consent_text", "waiting", "check_text", "block_text", "author")
            if not getattr(wording, field)
        ]
        assert not missing, wording.fault
        assert min(len(wording.consent_text), len(wording.check_text), len(wording.block_text)) >= 2


def test_the_tables_are_patterns_that_folding_leaves_intact():
    """Folding lowers the case, so an escape like \\S would turn into another."""
    for wording in article2md_notices.OTHER_LANGUAGES:
        for name in wording.error_titles + wording.consent_titles:
            assert "\\" not in name and re.compile(article2md_extract._folded(name))
            assert not re.compile(article2md_extract._folded(name)).fullmatch("")
        for phrase in wording.error_text + wording.consent_text + wording.check_text:
            assert not set("()?[]\\") & set(phrase), phrase
