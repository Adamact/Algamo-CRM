---
version: 1.1
---

# Register över behandling: mall för organisationer som använder Älgamo CRM

> **Mall, inte juridisk rådgivning.** En personuppgiftsansvarig ska föra ett register över sin behandling av personuppgifter (artikel 30.1 i GDPR). Mallen är förifylld med den behandling som sker i Älgamo CRM. Den täcker inte organisationens behandling i andra system. Kontrollera varje uppgift mot hur ni faktiskt arbetar, fyll i [hakparenteserna] och spara registret hos er, inte i Älgamo CRM.

Del A är för varje organisation som använder Älgamo CRM. Del B är Älgamo Software AB:s eget register som personuppgiftsbiträde (artikel 30.2).

## Del A: Organisationens register (personuppgiftsansvarig)

### Uppgifter om den personuppgiftsansvarige

| | |
|:--|:--|
| Personuppgiftsansvarig | [Organisationens juridiska namn], organisationsnummer [Organisationsnummer] |
| Adress och kontakt | [Adress], [E-postadress eller kontaktsätt] |
| Företrädare i EU (art. 27) | Inte tillämpligt för en organisation etablerad i EU |
| Dataskyddsombud | [Namn och kontaktuppgifter, eller "Inget utsett"] |
| Ansvarig för registret | [Roll] |
| Senast uppdaterat | [Datum] |

### Behandling 1: Kund-, sponsor- och kontakthantering

| | |
|:--|:--|
| Ändamål | [Välj: Försäljning till företag och vård av kundrelationer / Sökande och skötsel av sponsorer och partner]: att kontakta personer i deras yrkesroll, föra affärsdialog, sköta avtal och leverera motprestationer, och föra över relationen när ansvariga byts. |
| Rättslig grund | Berättigat intresse (art. 6.1 f). Intresseavvägningen finns i Älgamo CRM under Inställningar → Integritet → Intresseavvägning, senast ändrad [datum]. Avtal (art. 6.1 b) när kontaktpersonen själv är avtalspart. Rättslig grund kan anges per kontakt. |
| Kategorier av registrerade | Kontaktpersoner hos kunder och potentiella kunder; kontaktpersoner hos sponsorer och partner; andra personer som förekommer i synkad e-post och anteckningar. |
| Kategorier av personuppgifter | Namn, titel eller roll, arbetsgivare; e-postadresser, telefonnummer, länk till LinkedIn-profil, föredraget språk; anteckningar och uppgifter; affärer, uppföljningar och kontakthändelser; varifrån uppgifterna kommer, rättslig grund, om personen har informerats, *Kontakta inte*; fältvis ändringshistorik. Inga känsliga personuppgifter och inga personnummer. |
| Källa | Den registrerade, dennes arbetsgivare, offentliga källor, evenemang, rekommendationer, import av kalkylfiler, synkad e-post. Källan sparas per kontakt. |
| Mottagare | Organisationens användare i Älgamo CRM. Personuppgiftsbiträde: Älgamo Software AB, enligt personuppgiftsbiträdesavtal version [1.0], godkänt [datum]. Underbiträden: se [underbiträdeslistan](underbitraden.md). Endast om nyhetsbrev används: organisationens eget konto hos Brevo SAS (Frankrike), enligt organisationens eget avtal med Brevo, för kontakter som får ta emot nyhetsbrevet. |
| Överföring till tredje land | Ingen lagring utanför EU. Microsoft (inloggning och e-post): EU Data Boundary; för begränsad överföring EU–US Data Privacy Framework och standardavtalsklausuler. Endast om nyhetsbrev används: Brevo lagrar i EU; åtkomst från Brevos koncernbolag och underbiträden utanför EU enligt Brevos dataskyddsavtal (standardavtalsklausuler). |
| Lagringstid | Så länge relationen är aktiv. Kontakter utan aktivitet i [24] månader (Gallra efter (månader)) flaggas och granskas: raderas, eller behålls till ett datum med angivet skäl. Kontakter hos kunder och sponsorer med aktiv status och kontakter i öppna eller vunna affärer flaggas inte. Ändringshistorik sparas så länge kontakten finns; vid permanent radering ersätts värdena i historiken. Raderade uppgifter försvinner ur säkerhetskopior inom 40 dagar. |
| Säkerhetsåtgärder | Se "Säkerhetsåtgärder i Älgamo CRM" nedan, och organisationens egna rutiner: [vem som är administratör, hur medlemmar tas bort när de slutar, utbildning]. |
| Invändning och rättigheter | *Kontakta inte* på kontakten; registerutdrag och permanent radering under Inställningar → Integritet. |

### Behandling 2: Synk av e-post och förberedda utkast

| | |
|:--|:--|
| Ändamål | Att samla e-posten med kunder, sponsorer och partner vid rätt kontakt, upptäcka svar och förbereda utkast som användaren själv skickar. |
| Rättslig grund | Berättigat intresse (art. 6.1 f), samma intresseavvägning som behandling 1. |
| Kategorier av registrerade | Avsändare och mottagare av synkad e-post; personer som nämns i e-posten. |
| Kategorier av personuppgifter | E-postmeddelanden (avsändare, mottagare, ämne, innehåll, tidpunkter) som rör en känd kontakt eller kund; förberedda utkast. Adresser och domäner som organisationen undantagit synkas inte. |
| Källa | Brevlådor i Microsoft 365 som användarna själva ansluter. |
| Mottagare | Som behandling 1. Brevlådan finns hos Microsoft enligt organisationens eget avtal med Microsoft. |
| Överföring till tredje land | Som behandling 1. |
| Lagringstid | Så länge meddelandet hör till en kontakt eller kund. Raderas med kontakten vid permanent radering. När användaren kopplar från sin brevlåda raderas dess token. |
| Säkerhetsåtgärder | Som behandling 1. Tjänsten kan inte skicka e-post: den har aldrig behörighet att skicka. |

### Behandling 3: Användarkonton och granskningslogg

| | |
|:--|:--|
| Ändamål | Behörighetsstyrning, säkerhet och spårbarhet: vem som har åtkomst och vem som gjort vad. |
| Rättslig grund | Berättigat intresse (art. 6.1 f) av säkerhet och spårbarhet; [för anställda: anställningsavtalet]. |
| Kategorier av registrerade | Organisationens användare (anställda, styrelseledamöter, funktionärer, ideella). |
| Kategorier av personuppgifter | Namn, e-postadress, roll och medlemskap, inloggningstidpunkter; i granskningsloggen åtgärd, tidpunkt, user agent och förkortad IP-adress. |
| Mottagare | Organisationens administratörer; Älgamo som personuppgiftsbiträde. |
| Lagringstid | Medlemskapet så länge personen är användare; ändringshistorik och granskningslogg sparas så länge organisationen använder Älgamo CRM. |

### Säkerhetsåtgärder i Älgamo CRM (art. 32)

Sammanfattning av [personuppgiftsbiträdesavtalets avsnitt 8](personuppgiftsbitradesavtal.md#8-säkerhetsåtgärder):

- Uppgifterna lagras i EU och är åtskilda från andra organisationers med radnivåsäkerhet i databasen.
- All trafik krypteras med TLS. Brevlådornas token lagras krypterade. Säkerhetskopior krypteras innan de lämnar servern.
- Lösenord hashas med argon2; inloggningsförsök begränsas; sessioner har tidsgränser.
- Fältvis ändringshistorik och granskningslogg som inte kan ändras.
- Applikationsloggar utan namn och adresser (30 dagar); webbserverns åtkomstlogg med IP-adress (14 dagar).
- Säkerhetskopior två gånger per dygn i 30 dagar plus 7 dagars ögonblicksbilder; återställningsövning varje kvartal.
- Inga analysverktyg, inga tredjepartsskript och ingen e-postsändning.

---

## Del B: Älgamos register som personuppgiftsbiträde (art. 30.2)

| | |
|:--|:--|
| Personuppgiftsbiträde | Älgamo Software AB, organisationsnummer 559579-6987, Kaptensgatan 8 A, 582 12 Linköping, support@algamo.se |
| Dataskyddsombud | Inget utsett |
| Personuppgiftsansvariga | Varje organisation som har godkänt personuppgiftsbiträdesavtalet. Förteckningen med namn, kontaktperson, godkänd avtalsversion och datum förs utanför detta offentliga repository. |
| Kategorier av behandling | Drift av Älgamo CRM: lagring, strukturering, sökning, export, radering och säkerhetskopiering av organisationernas uppgifter; synk av e-post och skapande av utkast i användarnas brevlådor; support efter beslut av organisationen. |
| Underbiträden | Se [underbitraden.md](underbitraden.md). |
| Överföring till tredje land | Som i underbiträdeslistan. |
| Säkerhetsåtgärder | [Personuppgiftsbiträdesavtalets avsnitt 8](personuppgiftsbitradesavtal.md#8-säkerhetsåtgärder) och [hotmodellen](../security/threat-model.md). |

---

## Ändringslogg

| Version | Datum | Ändring |
|:--|:--|:--|
| 1.0 | 2026-12-08 | Första versionen: del A med tre behandlingar i Älgamo CRM, del B för Älgamo som personuppgiftsbiträde. |
| 1.1 | 2026-12-13 | Behandling 1: nyhetsbrev via organisationens eget konto hos Brevo, endast om nyhetsbrev används. |
