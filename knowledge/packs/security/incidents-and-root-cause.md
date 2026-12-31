---
priority: support
domain: security
aspect: cassandra
summary: First hour of an incident, reproducing, bisecting, flaky failures, root cause, blameless postmortems.
---

# Incidents and Root Cause

## First hour of an incident (hacked server, breach, outage)

NIST SP 800-61 Rev. 3 (2025) organises response as **Detect, Respond, Recover**, with lessons feeding back into everything else. In practice:

1. **Say it out loud.** One person leads, one channel, write times down as you go.
2. **Stop the bleeding before finding the cause.** Roll back, disable the feature, isolate the machine.
3. **Preserve evidence before cleaning.** Copy logs, snapshot the disk. Reinstalling first destroys the answer.
4. **Suspected intrusion or hacked machine:** disconnect it from the network rather than powering off (memory is evidence), rotate credentials *from a clean machine*, and assume everything it could reach was reached.
5. **Tell people early.** Personal data involved means legal deadlines: under GDPR the authority must be told within 72 hours of becoming aware, unless risk to people is unlikely.

## Finding the root cause

- **Reproduce first.** Without a reproduction every fix is a guess. Then shrink it until removing anything makes it go away.
- **What changed?** Deploy, config, data, traffic, dependency, certificate, clock, disk space. Start there.
- **Halve the problem.** `git bisect` for history; half the pipeline for data; swap one part at a time for hardware.
- **One hypothesis at a time**, with the observation that would prove it wrong written down before looking.
- **Read the first error, not the last.** Later ones are usually consequences. In a Python traceback the last line names the error; the lowest frame in *your* code is where to start.
- **Test the instrument.** Point the probe at something known-good and known-bad. A check that cannot fail is not a check.

## Intermittent and flaky failures

| Pattern | Usual suspect |
|---|---|
| Fails only under load | Race, pool exhaustion, timeout |
| Fails only in the full test run | Shared state or order between tests |
| Fails at midnight, month end, in spring | Time zones, rollover, daylight saving |
| Works on one machine | Version, path, locale, case sensitivity, leftover state |
| Fails after hours or days | Leak, log filling the disk, expired token, counter overflow |
| Goes away when you add logging | Timing: a race |

## Postmortem

Explain how the system let a reasonable person do that. "Human error" is where the questions start. Write: timeline, impact, how it was noticed, contributing causes (there are always several), what went well, and actions with an owner and a date. Prefer actions that make the failure impossible or loud over ones that ask people to be careful.

Sources: NIST SP 800-61 Rev. 3; GDPR Article 33.
