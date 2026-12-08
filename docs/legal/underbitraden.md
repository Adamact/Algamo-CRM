---
version: 1.0
changed_at: 2026-12-08
---

# Underbiträden för Älgamo CRM

> **Mall, inte juridisk rådgivning.** Listan är bilaga till Älgamo Software AB:s [personuppgiftsbiträdesavtal](personuppgiftsbitradesavtal.md) och är den enda källan för vilka underbiträden Älgamo CRM använder. Den är skriven utan juridisk granskning.

Älgamo Software AB anlitar följande underbiträden för att driva Älgamo CRM. Nya eller utbytta underbiträden meddelas organisationerna minst 30 dagar i förväg, och organisationerna har rätt att invända (avtalets avsnitt 9). `changed_at` ovan är datumet då listan senast ändrades.

## Underbiträden

| Underbiträde | Ändamål | Personuppgifter | Var uppgifterna finns | Överföringsmekanism |
|:--|:--|:--|:--|:--|
| **Hetzner Online GmbH**, Tyskland | Serverdrift: applikationen, databasen, jobbkön och loggarna. Lagring av säkerhetskopior (Hetzner Storage Box). | Alla uppgifter i Älgamo CRM. Säkerhetskopiorna krypteras innan de lämnar servern, och Hetzner kan inte läsa dem. | EU: Tyskland eller Finland. Server: [Datacenter, fylls i]. Säkerhetskopior: [Storage Box-plats, fylls i: Falkenstein eller Nürnberg i Tyskland, eller Helsingfors i Finland]. | Ingen överföring till tredje land. |
| **Microsoft** (Microsoft Entra ID och Microsoft Graph); avtalspart [Microsoft-bolag enligt Älgamos avtal, fylls i] | Inloggning med Microsoft via Älgamos appregistrering. Åtkomst till användarens brevlåda för användarens räkning, när användaren själv ansluter den: läsa och synka e-post och skapa utkast. Aldrig behörighet att skicka e-post. | Vid inloggning: namn, e-postadress, klient-id och objekt-id för användarens Microsoft-konto. Vid ansluten brevlåda: e-postmeddelanden som Tjänsten läser och utkast som Tjänsten skapar. | Älgamos appregistrering finns i Älgamos klient (tenant) i EU. Brevlådan finns i organisationens egen Microsoft 365-klient enligt organisationens eget avtal med Microsoft. | Microsofts EU Data Boundary. För den begränsade överföring till tredje land som ändå kan ske: EU–US Data Privacy Framework och EU-kommissionens standardavtalsklausuler i Microsofts dataskyddstillägg. |

Brevlådan och dess innehåll lagras hos Microsoft under organisationens eget avtal med Microsoft. Den delen är inte Älgamos underbiträde. Det som Älgamo CRM hämtar ur brevlådan lagras hos Hetzner.

En organisation vars e-post inte ligger i Microsoft 365 eller Outlook kan använda Älgamo CRM utan e-postfunktionerna. Någon annan e-postleverantör används inte.

## Tjänster som inte är underbiträden

De här tjänsterna används för att bygga och driva Älgamo CRM men tar inte emot några personuppgifter ur tjänsten. De står här för öppenhetens skull.

| Tjänst | Vad den tar emot | Plats |
|:--|:--|:--|
| Extern drifts- och tillgänglighetsövervakning, [leverantör, fylls i] | Adressen till hälsokontrollen, signaler från schemalagda jobb (webbadresser och tidpunkter) och larm till Älgamos driftansvarige. Inga uppgifter ur Älgamo CRM. | EU: [plats, fylls i] |
| GitHub | Källkoden, ärenden och automatiska tester. Bara påhittade testuppgifter, aldrig riktiga personuppgifter. | USA |
| Let's Encrypt | Domännamnet `crm.algamo.se` för TLS-certifikatet. | USA |
| Lösenordshanterare för driften, [leverantör, fylls i] | Nycklar och lösenord för driften, bland annat nyckeln som läser de krypterade säkerhetskopiorna. Inga personuppgifter ur Älgamo CRM, men nycklarna skyddar dem och förvaras därför bara där och på papper. | [Plats, fylls i] |

Älgamo CRM använder inga analysverktyg, inget CDN, inga skript eller typsnitt från tredje part och ingen tjänst för att skicka e-post.

## Ändringslogg

| Version | Datum (`changed_at`) | Ändring |
|:--|:--|:--|
| 1.0 | 2026-12-08 | Första versionen: Hetzner Online GmbH och Microsoft. |
