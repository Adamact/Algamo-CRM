# Newsletter sending domain

How Älgamo's newsletter gets its own sending domain, so that bulk mail never affects the reputation of the domain used for one-to-one outreach from Microsoft 365. The newsletter is sent by the email-marketing service (ESP) chosen in [ADR 0003](../adr/0003-newsletter-esp.md), never by the CRM ([R1](../hard-rules.md#r1-never-send-email)). The operator creates the DNS records by hand; nothing here is automated (#140).

Every value below is a **placeholder**. Copy the real values from the ESP's dashboard into DNS. Never commit them to the repo.

## Why a separate subdomain

- **Reputation is per domain.** Mailbox providers score the From domain and the DKIM signing domain. A complaint spike or a bad list import on the newsletter would otherwise drag down `algamo.se`, which every salesperson's one-to-one email and the CRM's prepared drafts depend on.
- **Different senders, different records.** Microsoft 365 sends for `algamo.se`. The ESP sends for the subdomain with its own SPF include, DKIM keys and return-path. Keeping them apart means a change for one never breaks the other, and each gets its own DMARC reports.
- **The organizational domain still counts.** DMARC treats `news.algamo.se` as part of `algamo.se` for relaxed alignment, so the subdomain's own `_dmarc` record is what controls it. Set it explicitly (below) instead of relying on the apex record's `sp=`.

## The subdomain and addresses

| What | Value |
|:--|:--|
| Sending subdomain | `news.algamo.se` |
| From | the local part `nyhetsbrev` on `news.algamo.se`, display name "Älgamo" |
| Reply-To | a monitored mailbox on the main domain (the support mailbox), so replies reach a person |
| Return-path / bounce domain | the ESP's custom bounce host on the subdomain, e.g. `bounces.news.algamo.se` if the ESP supports it (see the ADR) |

A partner organization that wants a newsletter brings its own ESP account, API key and domain, and repeats this guide for its own subdomain, e.g. `news.example.com`.

## DNS records

Create these at the DNS host for `algamo.se`. The names are examples: the ESP's dashboard shows the exact host names it expects.

| Purpose | Type | Name | Value |
|:--|:--|:--|:--|
| Domain verification (if the ESP asks) | TXT | `news.algamo.se` | `<verification token from the ESP>` |
| SPF on the return-path host | TXT | `<return-path host>` (e.g. `bounces.news.algamo.se`) | `v=spf1 include:<ESP SPF host> -all` |
| Return-path / bounce domain | CNAME | `<return-path host>` | `<ESP bounce target>` |
| DKIM key 1 | CNAME or TXT | `<selector1>._domainkey.news.algamo.se` | `<DKIM target or public key from the ESP>` |
| DKIM key 2 (if the ESP gives two) | CNAME or TXT | `<selector2>._domainkey.news.algamo.se` | `<DKIM target or public key from the ESP>` |
| DMARC | TXT | `_dmarc.news.algamo.se` | `v=DMARC1; p=none; rua=mailto:<aggregate report address>; adkim=r; aspf=r` |

Notes:

- **SPF belongs to the envelope sender** (the return-path), not the From address. When the ESP uses its own bounce domain instead of a custom one, SPF does not align and DMARC passes on DKIM alone. That is enough for Gmail and Yahoo, but a custom return-path gives both.
- **DKIM must be signed with the subdomain** (`d=news.algamo.se`), not the ESP's shared domain. Otherwise DKIM does not align and DMARC fails. Use keys of at least 1024 bits; 2048 if the ESP offers it.
- **Do not add the ESP to the SPF record of `algamo.se`.** That record is Microsoft 365's, and SPF has a 10-lookup limit.
- **The aggregate report address** (`rua`) can be a mailbox on the main domain, e.g. a `dmarc@` alias, or a DMARC report service in the EU. If the address is on another domain, that domain must publish the authorization record for external reports.

## DMARC rollout

1. **Start at `p=none`** with `rua` set. This only reports; nothing is blocked.
2. **Read the aggregate reports for 2–4 weeks.** Every source sending as `news.algamo.se` should be the ESP, passing DKIM (and SPF, with a custom return-path).
3. **Move to `p=quarantine`** once the reports are clean: `v=DMARC1; p=quarantine; rua=mailto:<aggregate report address>; adkim=r; aspf=r`. Consider `pct=` to ramp up if the volume is large.
4. **Optionally `p=reject`** later, after another clean period.

If a report shows an unknown sender, find out what it is before tightening the policy.

## Gmail and Yahoo bulk-sender checklist

Gmail and Yahoo have required the following since February 2024 from senders of 5,000 or more messages a day. Meet them from the start, even at lower volume: they are what good deliverability looks like anyway.

- [ ] **SPF and DKIM both set up**, with DKIM keys of at least 1024 bits ([Google](https://support.google.com/a/answer/81126), [Yahoo](https://senders.yahooinc.com/best-practices/)).
- [ ] **DMARC published** with at least `p=none`, and **the From domain aligned** with the SPF or the DKIM domain ([Google](https://support.google.com/a/answer/81126), [Google FAQ](https://support.google.com/a/answer/14229414), [Yahoo](https://senders.yahooinc.com/best-practices/)).
- [ ] **One-click unsubscribe** per RFC 8058: `List-Unsubscribe` with an HTTPS URL plus `List-Unsubscribe-Post: List-Unsubscribe=One-Click`. Google does not accept a `mailto:` link alone ([Google](https://support.google.com/a/answer/81126), [Google FAQ](https://support.google.com/a/answer/14229414)). The ESP adds these headers; check that it does on a test send.
- [ ] **Unsubscribes honoured within 2 days** (48 hours) ([Google FAQ](https://support.google.com/a/answer/14229414), [Yahoo](https://senders.yahooinc.com/best-practices/)). The ESP does this at once; the CRM picks the opt-out up through its webhook and nightly reconciliation (#142).
- [ ] **Spam rate under 0.3 %**, and aim for under 0.1 % ([Google FAQ](https://support.google.com/a/answer/14229414), [Yahoo](https://senders.yahooinc.com/best-practices/)). Register `news.algamo.se` in [Google Postmaster Tools](https://postmaster.google.com/) to watch it.
- [ ] **Forward and reverse DNS and TLS** on the sending IPs. The ESP handles these for its own servers ([Google](https://support.google.com/a/answer/81126)).

Pages checked on 2026-12-12. The requirements change; read them again before the first send.

## Warm-up

A new sending domain has no reputation yet, so mailbox providers treat its first large sends with suspicion.

- **Start with confirmed subscribers only:** people who signed up through double opt-in (#143) or who are existing customers with a recorded legal basis (#138). Never a bought or scraped list, and never the whole CRM.
- **Grow the volume gradually.** Send the first newsletters to the most engaged recipients, then double the audience per send over a few weeks while the spam rate and bounces stay low.
- **Watch every send:** hard bounces, complaints and unsubscribes in the ESP, and the spam rate in Postmaster Tools. Stop and find the cause if any of them jumps.
- **Send consistently.** A steady rhythm (for example monthly) builds reputation better than rare large blasts.

## Related

- [ADR 0003: Newsletter ESP](../adr/0003-newsletter-esp.md): which service sends, and why.
- [Never send](../email/never-send.md): why the CRM itself never sends email.
- [Sub-processors](../legal/underbitraden.md): the ESP is listed there once chosen, marked "endast om nyhetsbrev används".
