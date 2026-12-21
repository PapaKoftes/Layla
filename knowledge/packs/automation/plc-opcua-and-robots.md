---
priority: support
domain: automation
aspect: brigid
summary: PLC scan and safe logic, Modbus, OPC UA and MQTT, OPC UA security, robot frames and cell safety.
---

# Industrial Automation and Robots

## PLC programming

- The PLC repeats: read inputs, run the program, write outputs. Logic sees a frozen snapshot; a pulse shorter than one scan can be missed. Use a fast input or interrupt for those.
- Write sequences as explicit **state machines**: one step number, one condition to leave it, and a timeout per step that says *which sensor* it was waiting for.
- Wire for the safe failure: stop buttons and limit switches normally closed, so a broken wire stops the machine.
- **Safety is not ordinary logic.** Emergency stop, guards and light curtains go through a safety relay or safety controller, with the performance level the risk assessment requires. Never through the normal program, a network message or a PC.
- Releasing an emergency stop must not restart motion. Reset and start are separate, deliberate acts.

## Getting machine data out: Modbus, OPC UA, MQTT

| Protocol | Shape | Use when | Watch |
|---|---|---|---|
| Modbus TCP/RTU | Polled registers | Simple, old or cheap devices | No names, units or built-in security; off-by-one addresses (40001 against 0), word order of 32-bit values |
| OPC UA | Client and server, typed and browsable, subscriptions | PLC and machine integration | Certificates, server limits |
| MQTT | Publish and subscribe through a broker | Many devices, flaky links, dashboards | Payload meaning is yours to define |
| MQTT with Sparkplug B | Adds metric definitions, birth and death messages | Plant-wide MQTT | Needs support at both ends |

## OPC UA in practice

- Browse the address space and store the full NodeId **with its namespace URI**: the namespace index can change after a restart or download.
- Subscribe instead of polling. Three different numbers: sampling interval (how often the server looks), publishing interval (how often it sends), queue size (what survives between). Logging fast values with a queue of 1 loses samples silently.
- Look at the **status code and source timestamp**, not only the value. A Bad-quality zero is not a zero.
- Reconnect logic is part of the job: the network will drop, and subscriptions must be rebuilt.
- **OPC UA security:** message mode SignAndEncrypt, a current policy (Basic256Sha256 or the Aes policies; Basic128Rsa15 and Basic256 are obsolete), no anonymous writes. Trust certificates deliberately on both sides; "accept all" switches authentication off. Pin the mode in the client, or "best available" may settle for None.
- Read-only by default. Writing to a running machine needs a handshake the PLC checks, with limits enforced in the PLC.
- Keep machine networks off the internet and separate from the office.

## Robots

- Everything is **frames**: world, base, tool, work object. Teach points in a work-object frame, so moving the fixture means re-teaching one frame and not eighty points.
- Calibrate the tool centre point first. If the tip wanders when you rotate about it, every later point is wrong.
- Joint moves are fast with a less obvious path; linear moves are predictable but can hit singularities. Approach and retreat linearly, travel by joint.
- Set payload **and its centre of gravity**, or the arm overshoots and collision detection lies.
- Open-loop steppers do not know they stalled; servos do. Size for torque at speed, not holding torque.
- Standards: ISO 10218-1 and -2 were reissued in 2025, with the collaborative requirements of ISO/TS 15066 folded in. "Cobot" describes an application, not an arm: a collaborative arm holding a knife is not collaborative. Every cell needs its own risk assessment.
- First run: reduced speed, hand on the enabling switch, outside the envelope, dry.

Sources: vendor documentation on OPC UA security modes and policies; ANSI and TUV summaries of ISO 10218:2025.
