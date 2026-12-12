---
version: 1.1
---

# Personuppgiftsbiträdesavtal för Älgamo CRM

<!-- repo-only: shown on GitHub, not in the app (frontend/src/legal/documents.ts) -->
> **Mall, inte juridisk rådgivning.** Det här är Älgamo Software AB:s standardavtal enligt artikel 28 i dataskyddsförordningen (GDPR). Det är skrivet utan juridisk granskning. Läs det noga och låt gärna en jurist granska det innan ni godkänner det.
<!-- /repo-only -->

Det här är Älgamo Software AB:s standardavtal enligt artikel 28 i dataskyddsförordningen (GDPR). Text inom [hakparenteser] fylls i av Organisationen.

## 1. Parter

**Personuppgiftsbiträde:** Älgamo Software AB, organisationsnummer 559579-6987, Kaptensgatan 8 A, 582 12 Linköping, kontakt för dataskyddsfrågor: support@algamo.se ("Älgamo").

**Personuppgiftsansvarig:** [Organisationens juridiska namn], organisationsnummer [Organisationsnummer], [Adress], kontaktperson för dataskyddsfrågor: [Namn och roll] ("Organisationen").

Om kontot i tjänsten används av en del av en större juridisk person, till exempel en sektion i en förening, en studentkår eller en institution vid ett universitet, är det i regel den juridiska personen som är personuppgiftsansvarig. Ange då den juridiska personen ovan och kontrollera om den har egna krav på personuppgiftsbiträdesavtal.

Avtalet gäller inte för Älgamos egen organisation i tjänsten. Där är Älgamo Software AB själv personuppgiftsansvarig.

## 2. Definitioner

Begrepp som *personuppgifter*, *behandling*, *personuppgiftsansvarig*, *personuppgiftsbiträde*, *registrerad* och *personuppgiftsincident* har samma betydelse som i GDPR.

- **Tjänsten:** Älgamo CRM, webbtjänsten på `crm.algamo.se` som Älgamo driver.
- **Organisationens konto:** Organisationens organisation i Tjänsten med dess uppgifter.
- **Användare:** en person som är medlem i Organisationens konto.
- **Huvudavtalet:** de villkor eller det avtal enligt vilket Organisationen använder Tjänsten, även när Tjänsten är kostnadsfri.

## 3. Föremål, varaktighet, art och ändamål

**Föremål.** Älgamo behandlar personuppgifter för Organisationens räkning när Organisationen använder Tjänsten för att hantera kunder, kontaktpersoner, affärer, sponsorer och partner.

**Art.** Lagring, strukturering, sökning, ändring, export, radering och säkerhetskopiering av de uppgifter som Användarna lägger in, importerar eller synkar till Tjänsten; synk av e-post från Användarnas egna Microsoft 365-brevlådor och skapande av utkast i dem, om en Användare ansluter sin brevlåda.

**Ändamål.** Att tillhandahålla Tjänsten enligt Huvudavtalet: kund- och kontakthantering, affärsuppföljning, uppföljningspåminnelser och förberedda e-postutkast. Älgamo använder inte uppgifterna för egna ändamål, säljer dem inte och använder dem inte för att träna eller förbättra andra tjänster.

**Varaktighet.** Avtalet gäller så länge Organisationen använder Tjänsten och därefter till dess att uppgifterna har återlämnats och raderats enligt avsnitt 16.

## 4. Kategorier av personuppgifter

- **Kontaktuppgifter:** namn, titel eller roll, arbetsgivare, e-postadresser, telefonnummer, länk till LinkedIn-profil, föredraget språk.
- **Affärsmässigt e-postinnehåll:** e-postmeddelanden (avsändare, mottagare, ämne, innehåll och tidpunkter) som synkas från en Användares anslutna brevlåda. Bara meddelanden som rör en känd kontakt eller kund lagras. Dessutom förberedda utkast.
- **Anteckningar och uppgifter:** fritext som Användarna skriver, till exempel mötesanteckningar.
- **Historik:** affärer, uppföljningar och kontakthändelser, fältvis ändringshistorik (vem ändrade vad och när) och granskningslogg.
- **Integritetsuppgifter:** rättslig grund, varifrån uppgifterna kommer, om personen har informerats om behandlingen, och spärren *Kontakta inte*.
- **Importerade uppgifter:** de kolumner ur en kalkylfil som en Användare väljer att importera. Själva filen läses i webbläsaren och når aldrig servern.
- **Uppgifter om Användare:** namn, e-postadress, roll och medlemskap, inloggningstidpunkter, Microsoft-kontots klient-id och objekt-id vid inloggning med Microsoft, och i granskningsloggen webbläsarens user agent och en förkortad IP-adress.

Tjänsten är inte avsedd för känsliga personuppgifter (artikel 9) eller personnummer. Organisationen ansvarar för att Användarna inte skriver in sådana uppgifter i fritextfält.

## 5. Kategorier av registrerade

- Kontaktpersoner hos Organisationens kunder och potentiella kunder.
- Kontaktpersoner hos sponsorer, partner och andra samarbetsparter.
- Andra personer som förekommer i synkad e-post eller i anteckningar.
- Användare i Organisationens konto.

## 6. Dokumenterade instruktioner

Älgamo behandlar personuppgifterna endast enligt Organisationens dokumenterade instruktioner. Instruktionerna är detta avtal, Huvudavtalet och de val Organisationen och dess Användare gör i Tjänstens funktioner, till exempel att importera, radera, exportera eller ansluta en brevlåda. Ytterligare instruktioner lämnas skriftligen.

Älgamo informerar Organisationen omedelbart om en instruktion enligt Älgamos bedömning strider mot GDPR eller annan dataskyddslagstiftning. Om unionsrätten eller svensk rätt kräver att Älgamo behandlar uppgifterna på annat sätt informerar Älgamo Organisationen om det innan behandlingen sker, om lagen inte förbjuder det.

## 7. Sekretess

Endast personer hos Älgamo som behöver det för att driva Tjänsten har åtkomst till personuppgifterna, och de är bundna av tystnadsplikt genom avtal eller lag. I dag är det en driftansvarig person. Åtkomsten används bara för de ändamål som anges i avsnitt 12.

## 8. Säkerhetsåtgärder

Älgamo vidtar tekniska och organisatoriska åtgärder enligt artikel 32. En sammanfattning av hotmodellen ([hotmodellen](../security/threat-model.md)):

- **Åtskillnad mellan organisationer:** varje organisations uppgifter är åtskilda med radnivåsäkerhet i databasen (row-level security) och explicita filter i varje fråga; applikationen ansluter med en roll som inte kan kringgå skyddet, och varje endpoint testas automatiskt mot läckor mellan organisationer.
- **Kryptering:** all trafik går över TLS 1.2 eller 1.3 med HSTS. Brevlådornas OAuth-token lagras krypterade med en roterbar nyckelring. Säkerhetskopior krypteras innan de lämnar servern, och nyckeln som läser dem förvaras offline.
- **Åtkomst och inloggning:** lösenord hashas med argon2, inloggningsförsök begränsas, sessioner har en absolut livstid (30 dagar) och en tidsgräns vid inaktivitet (7 dagar), medlemskap kontrolleras vid varje anrop, och dyra funktioner som export har hastighetsbegränsningar.
- **Spårbarhet:** varje ändring sparas i en fältvis historik och varje ändrande anrop i en granskningslogg. Båda kan bara läggas till, inte ändras.
- **Loggar utan personuppgifter:** applikationsloggarna identifierar personer och organisationer med id, aldrig med namn eller adress, och sparas 30 dagar. Webbserverns åtkomstlogg innehåller IP-adress men aldrig frågesträngar och sparas 14 dagar.
- **Webbläsaren:** strikt Content Security Policy, inga tredjepartsskript, ingen analys, inget CDN och inga externa typsnitt.
- **Drift:** servern delas med en annan av Älgamos tjänster; Tjänsten körs isolerad med egen systemanvändare, egen databas och egna roller, egen Redis-användare och resursgränser. Driftkontona skyddas med flerfaktorsinloggning och SSH med nycklar.
- **Kontinuitet:** säkerhetskopior två gånger per dygn till lagring i EU, med återställningsövning varje kvartal ([drift: säkerhetskopiering](../operations.md#backup-och-återställning)).
- **Utveckling:** källkoden är öppen; automatiska kontroller stoppar sändbehörighet för e-post, riktiga personuppgifter och hemligheter i koden, och beroenden granskas automatiskt.

Älgamo ser över åtgärderna vid varje milstolpe i utvecklingen och uppdaterar hotmodellen när något ändras.

## 9. Underbiträden

Organisationen ger Älgamo ett allmänt förhandstillstånd att anlita de underbiträden som står i [underbiträdeslistan](underbitraden.md). Älgamo ingår skriftliga avtal med varje underbiträde med samma dataskyddsskyldigheter som i detta avtal och ansvarar gentemot Organisationen för underbiträdets fullgörande.

**Ändringar.** Älgamo meddelar Organisationen minst **30 dagar** innan ett underbiträde läggs till eller byts ut. Meddelandet skickas till Organisationens kontaktperson från Älgamos e-post, skrivet och skickat av en person (Tjänsten skickar ingen e-post, se avsnitt 11), och visas i Tjänsten när den funktionen finns (planerad i #114). Underbiträdeslistans `changed_at` visar när listan senast ändrades.

**Rätt att invända.** Organisationen får invända skriftligen mot ändringen inom 30 dagar från meddelandet. Parterna försöker då hitta en lösning. Om ingen lösning finns får Organisationen säga upp Huvudavtalet och detta avtal till dagen då ändringen träder i kraft, och uppgifterna återlämnas och raderas enligt avsnitt 16.

## 10. Behandling endast inom EU

Personuppgifterna lagras och behandlas inom EU/EES ([R6](../hard-rules.md#r6-eu-only)). Varje ny tjänst som lagrar eller behandlar uppgifter i Tjänsten måste ha en plats i EU och föras in i underbiträdeslistan innan den används.

Inloggning med Microsoft och åtkomst till brevlådan via Microsoft Graph sker inom Microsofts EU Data Boundary. För den begränsade överföring till tredje land som Microsoft ändå kan göra gäller mekanismerna i underbiträdeslistan. Älgamo överför i övrigt inga personuppgifter till tredje land.

## 11. Tjänsten skickar aldrig e-post

Tjänsten skickar aldrig e-post för Organisationens räkning ([R1](../hard-rules.md#r1-never-send-email), [så skickar Tjänsten aldrig e-post](../email/never-send.md)). Den förbereder utkast i Användarens egen brevlåda, och en människa trycker på Skicka. Tjänsten begär aldrig behörigheten att skicka e-post från Microsoft (`Mail.Send`), och skickar inte heller systemmejl såsom inbjudningar eller återställningslänkar. Uppföljningar förbereds men skickas eller schemaläggs aldrig automatiskt.

## 12. Driftåtkomst och supportåtkomst

**Plattformsadministration.** Den som administrerar plattformen hos Älgamo kan skapa organisationer och hantera konton, men ser inga uppgifter i Organisationens konto utan ett medlemskap ([rutin för nya organisationer](../runbooks/new-organization.md)).

**Driftåtkomst.** Älgamos driftansvarige har teknisk åtkomst till servern för drift, säkerhetskopiering, återställning och incidenthantering, och använder den bara för de ändamålen. Återställningsövningar görs på produktionsservern; riktiga uppgifter flyttas aldrig till testmiljö eller till en dator.

**Supportåtkomst (planerad, #33, ännu inte byggd).** Organisationens ägare ska kunna ge Älgamo tidsbegränsad supportåtkomst: högst 24 timmar, endast läsa eller läsa och ändra, med angiven anledning, möjlig att återkalla och loggad i Organisationens granskningslogg. Sådan åtkomst är behandling för Organisationens räkning enligt detta avtal och används bara för det ärende ägaren angett. Till dess funktionen finns ger Älgamo support utan åtkomst till Organisationens uppgifter, om inte Organisationen själv bjuder in en person från Älgamo som medlem. Även det är behandling för Organisationens räkning.

## 13. Hjälp med de registrerades rättigheter

Organisationen kan själv hantera de flesta begäranden i Tjänsten. Älgamo hjälper till med det som Organisationen inte kan göra själv, utan dröjsmål och senast inom 7 dagar från en skriftlig begäran. En begäran som når Älgamo direkt från en registrerad vidarebefordras till Organisationen utan att Älgamo besvarar den.

| Rättighet | Hur den hanteras | Rutin |
|:--|:--|:--|
| Tillgång, registerutdrag (art. 15) och dataportabilitet (art. 20) | En administratör söker upp personen under Inställningar → Integritet → Begäran om registerutdrag och laddar ner en zip-fil med allt Organisationen har om personen. Administratören lämnar själv ut den. | Bilaga 1, punkt 1 |
| Rättelse (art. 16) | Användarna ändrar uppgiften. Ändringen syns i historiken. | — |
| Radering (art. 17) | En administratör väljer Radera permanent (GDPR). Personen och allt som hör till hen raderas i en transaktion, även synkad e-post, och personens adress spärras så att den inte kommer tillbaka via synk eller import. | Bilaga 1, punkt 2 |
| Invändning (art. 21) | Kontakten markeras *Kontakta inte*. Då kan inga utkast förberedas och automatiska uppföljningar avbryts. Bara en administratör kan ta bort spärren, med en motivering. | Bilaga 1, punkt 3 |
| Lagringsbegränsning | Kontakter utan aktivitet under en tid som Organisationen väljer (standard 24 månader) flaggas för granskning (Gallring). Tjänsten raderar aldrig på egen hand. | Bilaga 1, punkt 4 |

## 14. Personuppgiftsincidenter

Älgamo underrättar Organisationen **utan onödigt dröjsmål** efter att ha fått kännedom om en personuppgiftsincident som berör Organisationens uppgifter, med målet **inom 24 timmar**. Underrättelsen innehåller så långt det är känt: vad som hänt, vilka kategorier och ungefär hur många registrerade och poster som berörs, sannolika konsekvenser, vidtagna och föreslagna åtgärder, och en kontaktperson. Det som inte är känt ännu lämnas så snart det är känt.

Organisationen beslutar om anmälan till Integritetsskyddsmyndigheten (IMY) och information till de registrerade. Älgamo hjälper till med uppgifter och åtgärder. Älgamo dokumenterar varje incident. Rutin: Bilaga 1, punkt 5.

## 15. Konsekvensbedömning, förhandssamråd och granskning

Älgamo hjälper Organisationen med konsekvensbedömningar (art. 35) och förhandssamråd (art. 36) genom att lämna den information om Tjänsten som behövs. Mycket av den finns redan offentligt i Tjänstens dokumentation.

Älgamo ger Organisationen tillgång till den information som behövs för att visa att skyldigheterna i artikel 28 uppfylls, och möjliggör och bidrar till granskningar, även inspektioner, som Organisationen eller en revisor som Organisationen utsett gör. Granskning begärs skriftligen minst 30 dagar i förväg, sker under kontorstid utan att störa andra organisationers uppgifter, och bekostas av Organisationen om inte granskningen visar en väsentlig brist hos Älgamo.

## 16. Återlämning och radering när avtalet upphör

När avtalet upphör ska Älgamo, efter Organisationens val, återlämna personuppgifterna och därefter radera dem, om inte lag kräver att de sparas. Rutin: Bilaga 1, punkt 6.

- **Återlämning:** Organisationen får en export av sina uppgifter. Exporten av hela organisationen är planerad (#64); till dess tar Älgamo fram en export på begäran.
- **Avslut och respitperiod (planerad rutin, #118, ännu inte byggd):** åtkomsten stängs, brevlådekopplingar tas bort och deras token förstörs, och kontot blir skrivskyddat under 30 dagar. Därefter raderas alla Organisationens uppgifter, och Organisationen får ett intyg om radering. Till dess rutinen är byggd görs motsvarande steg manuellt av Älgamo.
- **Säkerhetskopior:** raderade uppgifter försvinner ur alla säkerhetskopior **inom 40 dagar**: säkerhetskopiorna sparas 30 dagar och därutöver 7 dagliga ögonblicksbilder ([drift: säkerhetskopiering](../operations.md#backup-och-återställning)). Om en säkerhetskopia måste återställas under den tiden raderas de raderade uppgifterna igen innan någon använder Tjänsten.

## 17. Ansvar, ändringar och tillämplig lag

Varje part ansvarar för sina egna skyldigheter enligt GDPR och för skada enligt artikel 82. Ansvarsbegränsningar i Huvudavtalet gäller även detta avtal, i den mån lagen tillåter det.

Vid motstridighet gäller detta avtal före Huvudavtalet i frågor om personuppgifter. Älgamo kan uppdatera avtalet, till exempel när Tjänsten ändras. En ny version får nytt versionsnummer, ändringarna står i ändringsloggen, och Organisationen godkänner den nya versionen. Ändringar i underbiträdeslistan hanteras enligt avsnitt 9.

Svensk lag gäller. Tvister avgörs av allmän domstol i Sverige.

## 18. Godkännande

Avtalet godkänns av en person med behörighet att företräda Organisationen. Godkännandet sparas med vem, när, i vilken roll och vilken version.

- I Tjänsten: en administratör godkänner under Inställningar → Integritet → Personuppgiftsbiträdesavtal, anger sin roll och bekräftar sin behörighet (planerat, #114).
- Till dess: skriftligen, genom att Organisationen undertecknar eller skriftligen bekräftar avtalet till Älgamo.

| | Personuppgiftsansvarig | Personuppgiftsbiträde |
|:--|:--|:--|
| Organisation | [Organisationens juridiska namn] | Älgamo Software AB |
| Namn | [Namn] | [Namn] |
| Roll | [Roll] | [Roll] |
| Datum | [Datum] | [Datum] |
| Avtalsversion | 1.1 | 1.1 |

## Bilaga 1: Rutiner och var de beskrivs

Rutinerna är beskrivna i Tjänstens offentliga dokumentation. Rutiner markerade *planerad* finns ännu inte i Tjänsten; hänvisningarna kontrolleras igen när de byggs.

| Punkt | Rutin | Status | Beskrivning |
|:--|:--|:--|:--|
| 1 | Registerutdrag (export av en persons uppgifter) | Finns (#115) | Inställningar → Integritet → Begäran om registerutdrag; innehållet i filen: [exportens kod](../../src/crm/gdpr/export.py); tabellerna som omfattas: [registret över tabeller](../../src/crm/gdpr/registry.py) |
| 2 | Permanent radering, spärrlista och radering igen efter återställning | Finns (#116) | [gdpr.md, avsnitten "Who and how" till "Erasure journal and restores"](../security/gdpr.md#who-and-how) |
| 3 | Invändning, *Kontakta inte* | Finns (#111); spärren vid import planerad (#112) | Kontaktens avsnitt Integritet; [gdpr.md, "Suppression list"](../security/gdpr.md#suppression-list) |
| 4 | Gallring | Finns (#117) | [gdpr.md, "Retention review"](../security/gdpr.md#retention-review-gallring) |
| 5 | Personuppgiftsincidenter | Finns (#101) | [incident-response.md, avsnitt 3 "Breach assessment (GDPR)"](../ops/incident-response.md#3-breach-assessment-gdpr) |
| 6 | Säkerhetskopior, 30 dagar plus 7 dagars ögonblicksbilder (inom 40 dagar) | Finns (#110) | [operations.md, "Backup och återställning"](../operations.md#backup-och-återställning) och ["After any restore"](../operations.md#after-any-restore) |
| 7 | Avslut av en organisation: respitperiod, verifierad radering, intyg om radering | Planerad (#118) | Issue #118; export av hela organisationen: #64 |
| 8 | Supportåtkomst | Planerad (#33) | Issue #33 |
| 9 | Godkännande av avtalet och meddelande om nya underbiträden i Tjänsten | Planerad (#114) | Issue #114 |

## Ändringslogg

| Version | Datum | Ändring |
|:--|:--|:--|
| 1.0 | 2026-12-08 | Första versionen. |
| 1.1 | 2026-12-12 | Redaktionellt: hänvisningar med beskrivande namn i stället för filnamn. Inget i sak är ändrat. |
