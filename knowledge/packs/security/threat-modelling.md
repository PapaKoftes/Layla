---
priority: support
domain: security
aspect: cassandra
summary: A one-hour threat model - assets, trust boundaries, STRIDE, ranking - and failure modes (FMEA, pre-mortem).
---

# Threat Modelling and Failure Analysis

## A threat model in one hour

1. **Draw the data flow.** Processes, stores, external parties, and the arrows between them.
2. **Mark trust boundaries** - every place data crosses from less trusted to more trusted: browser to server, internet to LAN, plugin to host, model output to tool call. Nearly every finding sits on one.
3. **Name the assets** and who wants them. A home server's attacker is a bot scanning the internet or a curious housemate, not a state. Defend against the attacker you have.
4. **Walk STRIDE at each boundary** (below).
5. **Rank** by likelihood times impact, then pick: fix, reduce, transfer, or accept. Accepting is legitimate when someone names it and writes it down.

| STRIDE threat | Ask |
|---|---|
| Spoofing | Can someone pretend to be this user, device or service? |
| Tampering | Can data be changed on the way or at rest? |
| Repudiation | Could someone deny doing it, with no log to say otherwise? |
| Information disclosure | What leaks through errors, logs, timing, backups? |
| Denial of service | What is the cheapest request that costs us the most? |
| Elevation of privilege | What can an ordinary user reach that only an admin should? |

## Applications with an AI model inside

Treat model output as untrusted input. Text the model reads (a web page, a file, an email) can carry instructions. So the model proposes, code checks, and a human approves anything irreversible. Do not give one agent all three of private data, untrusted content, and a way to send data out.

## Failure modes without an attacker

- **FMEA:** for each component list how it fails, the effect, and how you would notice. The dangerous row is *severe effect, no detection*.
- **Pre-mortem:** "It is six months from now and this failed badly. What happened?" People name risks in the past tense that they will not raise as objections.
- **Single points of failure** include people, accounts, domains, certificates with an expiry date, and the one laptop with the key on it.
- **Backups:** three copies, two kinds of media, one off site, and at least one that the machine being backed up cannot delete. An untested restore is not a backup.
