# Student Project Proposal — First TA Meeting

**Course:** Advanced Networks, Fall 2026  
**Team members (3–4 students; one per line):**

- Yasna Nooshirvani — 401106674
- Zahra Ghassabi — 402106337
- Amirmohammad Gomar — 401106425
- Abolfazl Sheikhha — 401106147

**Selected project area:** Internet Routing, WAN & CDN  
**Working title:** Who Picks Your Replica? Latency Inflation and Failover Trade-offs of DNS-Based vs. Anycast CDN Replica Selection  
**Date / version:** December 2, 2026 (Mininet revision)  
**Proposal submission deadline:** **Thursday, November 12, 2026**. Submit this Markdown proposal to the **Advanced Networks course on Quera** using the designated project-proposal assignment. Follow the cutoff time displayed on Quera.

**Team announcement and TA meeting arrangement:** **By Friday, November 13, 2026**, announce your team (all 3–4 members) through the course-announced channel. **After submitting the proposal on Quera**, contact your assigned TA and agree on a time for the first project meeting **by Friday, November 13**. The planned first-meeting window is **November 9–13**, so coordinate promptly. Every member must attend.

> **Purpose:** Present an initial research direction that the team can discuss and revise with its TA. Focus on the **matrix, research question(s), and relation to research**. This is not an implementation contract or a final task breakdown. Keep the Markdown document concise and focused; use only the detail needed to justify your choices and support the first TA discussion. Replace the bracketed instructions.
>
> **Required preparation:** Before the first TA meeting, **every student must be sufficiently familiar with the selected project topic to explain and defend the team's research questions and its choice of domains, design aspects, and investigated matrix cells**. Be ready to discuss relevant networking mechanisms, alternative choices, assumptions, expected trade-offs, and how the questions might be investigated. Each student should be able to identify at least one relevant alternative and explain why the team's initial direction is worth testing. A list of buzzwords or AI-generated justifications without understanding is not sufficient. The TA may question any member about the whole proposal, with particular emphasis on their owned domain and design aspect. Explain specialized concepts clearly and support technical claims with evidence or reasoning that a TA unfamiliar with the topic can verify.

## 1. Problem and motivation

Who picks a client's CDN replica, and what happens when that choice becomes stale? Authoritative DNS can return a site's unicast address based on the recursive resolver's address or an EDNS Client Subnet (ECS) prefix. With IP anycast, several sites advertise the same prefix and the client's forwarding path determines which site receives the request. Either mechanism can select a replica with higher latency than another reachable site.

All clients, resolvers, authorities, origins, caches and routers run inside Mininet. We compare mechanisms on the same AS graph with identical eligible sites and workload. Each simulated provider has its own zone, origin, site pool and anycast prefix. Each edge has a unique unicast address and returns a provider and site identifier with its HTTP response. Cache placement, transport tuning and production deployment are outside the study.

## 2. Project matrix and responsibilities

P marks a primary investigation and C a supporting comparison.

| Design aspect ↓ / Subdomain → | D1 Client & DNS Resolution | D2 CDN Mapping & Edge Sites | D3 Interdomain Routing & Anycast | D4 WAN Data Path |
| --- | --- | --- | --- | --- |
| **A1 Routing & Path Selection** | — | — | **P** | C |
| **A2 Measurement & Characterization** | **P** | C | C | **P** |
| **A3 Traffic Engineering & Load Balancing** | — | **P** | C | — |
| **A4 Control-Plane Design & Management** | C | **P** | **P** | — |

| Member | Domain and design aspect | Deliverable and acceptance check |
| --- | --- | --- |
| Abolfazl Sheikhha | WAN data path and measurement | Configure servers, routers, links, delay, bandwidth and routing from a topology file. Define and collect per-client measurements. Changing one link delay should change the observed RTT of clients whose traffic traverses it. |
| Yasna Nooshirvani | CDN mapping and control-plane design | Deploy configurable authoritative DNS, an origin and caching edges. Verify a miss followed by a hit for the same object and identify the serving edge. Design topology and scenario files with predicted outcomes. |
| Amirmohammad Gomar (Amir) | Interdomain routing and path selection | Generate FRRouting sessions, prefix origination and import/export policies. Demonstrate a LOCAL_PREF change that moves a client to a different site. For a dataset-derived graph, document the snapshot, transformation and assumed policy values. |
| Zahra Ghassabi | Client resolution and traffic steering | Place recursive resolvers in configurable ASes, toggle ECS, and verify TTL and subnet-specific caching. With Amir, induce anycast mappings by advertising or withdrawing the same provider prefix at selected sites. Match each client's serving site to its installed route. |

## 3. Questions and experiments

**RQ1.** How much extra RTT do DNS and anycast introduce relative to the fastest reachable site of the same provider? Move a resolver while holding routing fixed, toggle ECS for the same clients, then change LOCAL_PREF while holding DNS and link delays fixed. Finally change one transit delay while preserving the chosen route. These paired runs distinguish resolver placement, BGP preference and data-path delay.

**RQ2.** How do DNS TTL, health detection and BGP withdrawal affect recovery and load distribution? Start with converged routes and populated resolver caches. Fail one edge at a recorded time. Compare an authority removing the edge from its answers with withdrawal of its anycast route. Record health detection and withdrawal separately from client recovery. In a separate overload scenario, keep the edge reachable and vary offered demand.

| Measurement | Definition |
| --- | --- |
| Replica selection and inflation | For each client and provider, record the DNS answer, returned HTTP site ID and median RTT over repeated probes to every reachable site-specific address in the same time window. Subtract the minimum candidate RTT from the selected site's candidate RTT and report their ratio. Count tied minima as optimal. Record timeouts separately. |
| Resolver behavior | Record resolver location, observed ECS prefix and scope, returned address, remaining TTL, lookup time and whether the authority saw a query. Compare cold and warm caches. |
| Anycast path | Record the shared destination, serving site, FRR selected AS_PATH, next hop, LOCAL_PREF and kernel forwarding route. Probe the shared address as well as each site's unicast address to expose path differences. |
| Recovery and balance | Probe at a fixed cadence. Report time from failure until at least 95% of clients receive a valid object for three consecutive rounds, plus failed requests and clients recovered out of clients tested. Count successful requests per edge and report maximum divided by mean for equal-capacity sites. |

Save topology, configs, workload seed, timestamps, raw per-client samples and route snapshots with each run. Repeat paired scenarios and report run-to-run variation and probe cadence. Include host load when interpreting small RTT differences or short convergence intervals.

## 4. Phases and research basis

1. **Pilot on a synthetic topology.** Start with two client ASes, two transit ASes and a provider with two edge attachments. Verify resolver and anycast catchments, object delivery and a cache hit. Add a second independently addressed provider and check that withdrawing provider A's prefix leaves provider B reachable.
2. **Controlled comparisons.** Add a multihomed AS with a high-preference, high-delay path. Cross local/shared resolver placement and ECS on/off with TTLs of 20, 60 and 300 seconds. Run steady-state, failure and asymmetric-demand scenarios one change at a time before combining factors.
3. **Dataset-informed topology coverage.** Sample connected AS subgraphs with different peering patterns and edge placements from a dated AS-relationship dataset. Convert relationship direction into FRR neighbor policy and compare candidate paths with archived AS paths where available. Record inferred relationships, synthetic delays, bandwidths and assumed LOCAL_PREF values separately. Run all measurements inside Mininet. Findings describe the emulated scenarios.

Calder et al. motivate comparing DNS and anycast against the same candidate sites. Chen et al. motivate testing how resolver placement affects mapping. [Anycast CDN performance](https://www.microsoft.com/en-us/research/?p=238021) · [End-user mapping](https://groups.cs.umass.edu/ramesh/wp-content/uploads/sites/3/2019/12/End-user-mapping-Next-generation-request-routing-for-content-delivery.pdf)

Moura et al. motivate the TTL experiments. RFC 7871 defines ECS cache scope. CAIDA's AS relationships provide a candidate input for later topology design. [DNS TTL study](https://ant.isi.edu/bib/Moura19b.html) · [RFC 7871](https://www.rfc-editor.org/rfc/rfc7871) · [AS relationships](https://www.caida.org/catalog/datasets/as-relationships/)

## 5. For the first TA discussion

Bring one request trace from client lookup through edge delivery, one paired run where policy and minimum RTT disagree, and one timed edge failure. Agree on the topology range the host can sustain, the minimum number of repeated runs and whether dataset-informed scenarios cover sufficiently different AS relationships.

**To complete together after the meeting:**

| Decision | Agreed outcome |
| --- | --- |
| Approved/revised matrix and research question(s) | [Record after meeting] |
| Scope changes / exclusions | [Record after meeting] |
| Phase 1 tasks, individual owners, and checkable definitions of done | [Record after meeting] |
| Required evidence / next meeting preparation | [Record after meeting] |

## 6. How the first TA meeting is scored

The meeting assesses **preparation, research judgment, and the ability to defend choices**, not completed implementation. Every team member attends and may be questioned about the complete proposal, particularly the domain **and** design aspect they own.

**Meeting score (out of 100 per student): 30 team points + 70 individual points.** All members receive the same score for the shared proposal; each student's remaining points depend on their *own* understanding and explanations.

| Criterion | Points | Evidence the TA looks for |
| --- | ---: | --- |
| **Team — networking problem and research question** | 10 | Clear motivation; meaningful, answerable question linked to networking design choices and trade-offs |
| **Team — matrix, priorities, and scope** | 10 | Coherent domains and aspects, justified investigated cells/exclusions, feasible boundaries, and alignment with the question |
| **Team — evaluation approach and feasibility** | 10 | Plausible baseline or comparison, relevant metrics/analysis, and awareness of constraints and risks |
| **Individual — grasp of owned domain and aspect** | 25 | Student explains **both** responsibilities, relevant mechanisms, and how they interact with each other and the end-to-end project |
| **Individual — defense of research questions and choices** | 30 | Student justifies why the questions and selected cells matter, discusses assumptions and credible alternatives, and answers technical follow-ups |
| **Individual — experimental reasoning and limitations** | 15 | Student explains what could be measured or compared, relevant uncertainties and limitations, and what results would support or challenge the proposed question |
| **Total per student** | **100** | **30 shared + up to 70 individually earned points** |

**How points are awarded:** For each criterion, the TA awards up to its maximum based on observed evidence. **Full credit** requires clear, specific, technically defensible reasoning; **partial credit** reflects meaningful but incomplete explanations or important unexamined assumptions; **little or no credit** reflects unsupported claims, missing preparation, or an inability to explain key decisions. Students remain responsible for substantiating their technical claims. Claims requiring specialist verification may be recorded for follow-up. The TA records brief evidence and feedback for each criterion, separately for each student where applicable. Other students' explanations cannot substitute for an individual's defense. A polished document alone cannot earn the individual points, and completed code is **not** required.

Phase 1 tasks and definitions of done are agreed with the TA during or after the meeting. Evidence-based revisions to the initial proposal are expected.
