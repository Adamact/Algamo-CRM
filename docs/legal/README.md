---
version: 1.1
---

# Juridiska dokument för Älgamo CRM

> **Mallar, inte juridisk rådgivning.** Dokumenten här är skrivna utan juridisk granskning. Älgamo Software AB rekommenderar att en jurist granskar dem innan organisationer som betalar för tjänsten börjar använda den.

Dokumenten är offentliga och innehåller inga kunduppgifter. De är skrivna på svenska; integritetsmeddelandet finns också på engelska. Appen visar avtalet under Inställningar → Integritet och underbiträdeslistan på den öppna sidan `/underbitraden` (#114); båda byggs in i appen från filerna här.

## Roller

- **Älgamos egen organisation:** Älgamo Software AB är personuppgiftsansvarig. Inget personuppgiftsbiträdesavtal behövs.
- **Alla andra organisationer:** organisationen är personuppgiftsansvarig för sina kontakter och Älgamo Software AB är personuppgiftsbiträde, även när tjänsten är gratis. Det kräver ett skriftligt avtal enligt artikel 28.
- **En del av en större juridisk person** (en sektion i en förening, en studentkår, en institution vid ett universitet): den juridiska personen är i regel personuppgiftsansvarig och kan ha egna krav och egna mallar.

## Dokumenten

| Dokument | Vad det är till för | Vem godkänner eller använder det |
|:--|:--|:--|
| [personuppgiftsbitradesavtal.md](personuppgiftsbitradesavtal.md) | Personuppgiftsbiträdesavtalet (art. 28) mellan organisationen och Älgamo, med en bilaga som visar var varje rutin finns. | Godkänns av en person med behörighet att företräda organisationen, och av Älgamo. I appen av en administratör, med roll och bekräftad behörighet; godkännandet sparas i organisationens historik (vem, när, roll, version). |
| [underbitraden.md](underbitraden.md) | Den enda listan över Älgamos underbiträden, med ändamål, plats och överföringsmekanism, och tjänster som inte är underbiträden. Bilaga till avtalet. | Ägs av Älgamo. Organisationerna meddelas 30 dagar före en ändring och kan invända. |
| [integritetsmeddelande-mall.md](integritetsmeddelande-mall.md), [på engelska](integritetsmeddelande-mall.en.md) | Mall för information till de registrerade (art. 13 och 14), i två varianter: B2B-försäljning och sponsring/partnerskap. | Organisationen anpassar och publicerar den på sin webbplats och lägger in länken under Inställningar → Integritet. |
| [behandlingsregister-mall.md](behandlingsregister-mall.md) | Mall för registret över behandling (art. 30.1), förifylld med behandlingen i Älgamo CRM; del B är Älgamos eget register som biträde (art. 30.2). | Organisationen fyller i och förvarar sitt register. Älgamo för del B. |

## Regler

- **Nya externa tjänster:** en ny extern tjänst som tar emot personuppgifter ur Älgamo CRM förs in i [underbitraden.md](underbitraden.md) **och** i [hosting.md](../hosting.md) i samma pull request, med en plats i EU ([R6](../hard-rules.md#r6-eu-only)). En tjänst som inte tar emot personuppgifter förs in i listan över tjänster som inte är underbiträden.
- **Ändrad underbiträdeslista:** höj `version`, sätt `changed_at` till dagens datum och skriv en rad i ändringsloggen. Uppdatera `SUBPROCESSORS_VERSION` och `SUBPROCESSORS_CHANGED_AT` i `src/crm/legal/versions.py` i samma pull request (ett test jämför dem). Administratörerna ser en banner i appen i 30 dagar från `changed_at`. Meddela organisationerna minst 30 dagar innan ändringen träder i kraft. Mejlet skrivs och skickas av en person från Älgamos egen e-post (tjänsten skickar ingen e-post, R1).
- **Ändrat avtal eller mall:** höj `version` och skriv en rad i ändringsloggen. En ny avtalsversion ska godkännas av organisationerna igen: höj `DPA_VERSION` i `src/crm/legal/versions.py` i samma pull request, så visar appen "Ny version att godkänna".
- **Hänvisningar till planerade rutiner** (#33 supportåtkomst, #64 export av hela organisationen, #118 avslut av en organisation) kontrolleras och uppdateras när de byggs.
- **Inga kunduppgifter här** ([R2](../hard-rules.md#r2-no-real-data-in-the-repo)): godkända avtal, förteckningen över organisationer och incidentrapporter förvaras utanför repositoryt.

## När en ny organisation börjar

Utöver [runbooken för en ny organisation](../runbooks/new-organization.md):

1. En administratör i organisationen har godkänt den gällande versionen av personuppgiftsbiträdesavtalet under Inställningar → Integritet. Älgamos egen organisation sätts i stället till `controller_self` med `crm org-set-gdpr-role <org_id> controller_self` (en gång, vid driftsättningen) och har inget avtal att godkänna.
2. Organisationen har fått länken till underbiträdeslistan och mallarna för integritetsmeddelande och behandlingsregister.
3. Organisationens kontaktperson har fått Älgamos break-glass-uppgifter ([operator-hardening.md](../ops/operator-hardening.md#break-glass)).
4. `GDPR_SUPPRESSION_KEY` är satt i produktion; utan den vägrar tjänsten permanent radering ([gdpr.md](../security/gdpr.md#suppression-list)).
5. **E-post kräver Microsoft 365.** En organisation vars e-post inte ligger i Microsoft 365 eller Outlook kan använda allt utom e-postfunktionerna (synk, utkast, svarsdetektering) tills en annan leverantör finns (Later). Säg det innan organisationen börjar.

Mer om biträden hos IMY: <https://www.imy.se/verksamhet/dataskydd/det-har-galler-enligt-gdpr/personuppgiftsbitraden/>.

## Ändringslogg

| Version | Datum | Ändring |
|:--|:--|:--|
| 1.0 | 2026-12-08 | Första versionen. |
| 1.1 | 2026-12-11 | Godkännandet i appen och sidan `/underbitraden` (#114): versionerna i `src/crm/legal/versions.py`, `crm org-set-gdpr-role`. |
