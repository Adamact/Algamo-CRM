---
version: 1.3
changed_at: 2026-12-14
---

# Underbiträden för Älgamo CRM

> **Mall, inte juridisk rådgivning.** Listan är bilaga till Älgamo Software AB:s [personuppgiftsbiträdesavtal](personuppgiftsbitradesavtal.md) och är den enda källan för vilka underbiträden Älgamo CRM använder. Den är skriven utan juridisk granskning.

Älgamo Software AB anlitar följande underbiträden för att driva Älgamo CRM. Nya eller utbytta underbiträden meddelas organisationerna minst 30 dagar i förväg, och organisationerna har rätt att invända (avtalets avsnitt 9). `changed_at` ovan är datumet då listan senast ändrades.

## Underbiträden

| Underbiträde | Ändamål | Personuppgifter | Var uppgifterna finns | Överföringsmekanism |
|:--|:--|:--|:--|:--|
| **Hetzner Online GmbH**, Tyskland | Serverdrift: applikationen, databasen, jobbkön och loggarna. Lagring av säkerhetskopior (Hetzner Storage Box). | Alla uppgifter i Älgamo CRM. Säkerhetskopiorna krypteras innan de lämnar servern, och Hetzner kan inte läsa dem. | EU: Finland. Servern och säkerhetskopiorna (Hetzner Storage Box) finns i Hetzners datacenter i Helsingfors. | Ingen överföring till tredje land. |
| **Microsoft** (Microsoft Entra ID och Microsoft Graph); avtalspart Microsoft Ireland Operations Limited | Inloggning med Microsoft via Älgamos appregistrering. Åtkomst till användarens brevlåda för användarens räkning, när användaren själv ansluter den: läsa och synka e-post och skapa utkast. Aldrig behörighet att skicka e-post. | Vid inloggning: namn, e-postadress, klient-id och objekt-id för användarens Microsoft-konto. Vid ansluten brevlåda: e-postmeddelanden som Tjänsten läser och utkast som Tjänsten skapar. | Älgamos appregistrering finns i Älgamos klient (tenant) i EU. Brevlådan finns i organisationens egen Microsoft 365-klient enligt organisationens eget avtal med Microsoft. | Microsofts EU Data Boundary. För den begränsade överföring till tredje land som ändå kan ske: EU–US Data Privacy Framework och EU-kommissionens standardavtalsklausuler i Microsofts dataskyddstillägg. |

Brevlådan och dess innehåll lagras hos Microsoft under organisationens eget avtal med Microsoft. Den delen är inte Älgamos underbiträde. Det som Älgamo CRM hämtar ur brevlådan lagras hos Hetzner.

En organisation vars e-post inte ligger i Microsoft 365 eller Outlook kan använda Älgamo CRM utan e-postfunktionerna. Någon annan e-postleverantör används inte.

**Nyhetsbrev (endast om organisationen använder nyhetsbrev).** Organisationen ansluter då sitt eget konto hos e-posttjänsten Brevo SAS, Frankrike, och skriver och skickar nyhetsbrevet där. Älgamo CRM håller kontots mottagarlistor aktuella på organisationens instruktion: e-postadress, namn och listtillhörighet för de kontakter som får ta emot nyhetsbrevet, och tar emot avregistreringar, studsar och spamanmälningar tillbaka. Kontot och dess innehåll finns hos Brevo under organisationens eget avtal med Brevo. Den delen är inte Älgamos underbiträde. Brevo lagrar uppgifterna i EU (Frankrike, Tyskland och Belgien); Brevos koncernbolag i USA och Indien och vissa amerikanska underbiträden kan få åtkomst för drift och support, enligt Brevos eget dataskyddsavtal. Älgamo CRM skickar aldrig själv något nyhetsbrev.

**Claude (endast om organisationen slår på Claude-anslutningen).** En administratör kan låta organisationens medlemmar ansluta AI-assistenten Claude från Anthropic PBC, USA, till Älgamo CRM. Anslutningen är avstängd tills en administratör slår på den. Varje medlem ansluter med sin egen inloggning och väljer organisation. Claude kan då läsa det medlemmen själv får se i Älgamo CRM: företag, kontakter, affärer, offerter, uppgifter, uppföljningar och anteckningar. Om en administratör dessutom tillåter ändringar via Claude, och medlemmen tillåter det när hen ansluter, kan Claude också skapa och ändra företag, kontakter, affärer, offerter, anteckningar och uppgifter i medlemmens namn, om medlemmens roll får ändra. Claude kan inte ta bort något, läser aldrig e-post och skickar inget. Det Claude läser och ändrar behandlas av Anthropic i USA, enligt de villkor som gäller för medlemmens Claude-konto. Administratören kan stänga av ändringar via Claude, och då kan Claude bara läsa. Administratören kan stänga av anslutningen, och då kopplas alla medlemmars anslutningar från direkt.

## Tjänster som inte är underbiträden

De här tjänsterna används för att bygga och driva Älgamo CRM men tar inte emot några personuppgifter ur tjänsten. De står här för öppenhetens skull.

| Tjänst | Vad den tar emot | Plats |
|:--|:--|:--|
| Extern drifts- och tillgänglighetsövervakning: Oh Dear (Immutable VOF, Belgien) | Adressen till hälsokontrollen, signaler från schemalagda jobb (webbadresser och tidpunkter) och larm till Älgamos driftansvarige. Inga uppgifter ur Älgamo CRM. | EU: Belgien |
| GitHub | Källkoden, ärenden och automatiska tester. Bara påhittade testuppgifter, aldrig riktiga personuppgifter. | USA |
| Let's Encrypt | Domännamnet `crm.algamo.se` för TLS-certifikatet. | USA |

Nycklar och lösenord för driften, bland annat nyckeln som läser de krypterade säkerhetskopiorna, förvaras offline hos Älgamo och inte hos någon molntjänst.

Älgamo CRM använder inga analysverktyg, inget CDN, inga skript eller typsnitt från tredje part och ingen tjänst för att skicka e-post.

## Ändringslogg

| Version | Datum (`changed_at`) | Ändring |
|:--|:--|:--|
| 1.0 | 2026-12-10 | Första versionen: Hetzner Online GmbH och Microsoft. |
| 1.1 | 2026-12-13 | Nyhetsbrev via organisationens eget konto hos Brevo: vad Älgamo CRM skickar dit och att Brevo inte är Älgamos underbiträde. Inga nya underbiträden. |
| 1.2 | 2026-12-14 | Claude-anslutningen: vad Anthropic tar emot när en organisation slår på den. |
| 1.3 | 2026-12-14 | Claude-anslutningen kan också skapa och ändra poster, om en administratör tillåter ändringar och medlemmen tillåter det. Inga nya underbiträden. |
