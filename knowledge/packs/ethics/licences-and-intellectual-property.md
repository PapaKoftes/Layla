---
priority: support
domain: ethics
aspect: lilith
summary: Choosing and obeying software licences (MIT, Apache, LGPL, GPL, AGPL), copyright, AI output, contracts.
---

# Licences, Copyright and Contracts

Orientation, not legal advice. For money or a dispute, pay a lawyer for an hour.

## No licence means no permission

Public on GitHub is not open source. Without a licence, others may look and little more.

## Open source licences compared

| Licence | You may | You must |
|---|---|---|
| MIT, BSD | Use in anything, including closed products | Keep the copyright notice |
| Apache-2.0 | Same, with an explicit patent grant | Keep notices, state changes; suing over patents ends your patent grant |
| MPL-2.0 | Combine with closed code | Share changes to the MPL files themselves |
| LGPL | Link from closed code | Share changes to the library; let users swap in their own version |
| GPL-3.0 | Use and sell | When you **distribute**, give the combined work's source under the GPL |
| AGPL-3.0 | Use and sell | Also offer source to users of your modified version **over a network** |

- Copyleft is triggered by distributing (AGPL adds network use), not by private use.
- MIT or Apache code can go into a GPL-3.0 project. GPL code cannot go into an MIT project and leave the whole MIT.
- Apache-2.0 and GPL-**2.0-only** are incompatible; GPL-3.0 is fine.
- "Non-commercial" and "source available" licences are not open source.
- AI model weights have their own licences with use restrictions. Read the actual file, not the badge. A fine-tune normally stays bound by its base model's terms.

## Which licence to choose

You want adoption: MIT or Apache-2.0 (Apache if patents matter). You want improvements shared back: GPL. You want that even when someone runs it as a service: AGPL. You want to sell exceptions to a copyleft licence: you need the rights to all the code, so agree that with contributors first.

## Copyright

Protects the expression, not the idea, method or fact. It arises automatically. Employers usually own what employees make in the job; **contractors often keep theirs unless the contract says otherwise.** Whether AI output can be protected depends on human authorship and on the country, and is still being argued.

## Reading a contract

1. What exactly do I owe, by when, and who decides it is done?
2. When am I paid, and what lets them not pay?
3. Who owns the work, including what I brought with me?
4. How does it end, and what survives the end (non-compete, confidentiality)?
5. What is my worst-case liability? Is it capped?
6. Whose law, whose court?

"It's standard" means "we wrote it". Strike what you cannot accept and send it back.
