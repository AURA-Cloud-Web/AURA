---
title: "IT559 Distributed Systems Winter 2026-27"
url: "https://ecampus.daiict.ac.in/webapp/intranet/index.jsp"
category: "Academics - Course Policies"
scraped_by: "Codex"
scraped_date: "2026-12-19"
team: "Squad D"
source_type: "PDF"
pdf_name: "IT559_DistributedSystems_Winter27 - Amit Mankodi.pdf"
course_code: "IT559"
faculty_name: ["Amit Mankodi"]
semester: "Winter 2026-27"
academic_year: "2026-27"
is_latest: true
authorization: ["faculty", "student"]
---

# IT559: Distributed Systems

## Course Overview
| Field | Details |
|---|---|
| **Course Code** | IT559 |
| **Course Name** | Distributed Systems |
| **Instructor(s)** | Amit Mankodi |
| **Slot** | 7 |
| **Credits** | 3-0-2-4 |
| **Semester Offered** | Winter 2026-27 |
| **Type** | Elective |
| **Program(s)** | UG and PG |
| **Year / Semester in Program** | Not stated in source document. |
| **Associated Lab** | 2 practical hours/week |
| **Prerequisites** | C and Python programming, operating systems and computer networks |
| **Foundation For** | Not stated in source document. |

## Course Description
Modern applications such as payment systems, cloud storage and messaging platforms run on many machines that fail independently and communicate over unreliable networks. This course covers the principles and engineering techniques for building such systems: system and failure models, communication and high-performance networked servers, time and ordering, coordination and consensus, replication and consistency, partitioning, distributed transactions, fault tolerance and observability. Students implement core protocols, including Raft, and test them under injected failures

## Course Outcomes (COs)
CO Outcome Suggested POs

| CO# | Description |
|---|---|
| 1 | Explain system and failure models and impossibility results (FLP, P1, P2 CAP) and their effect on design |
| 2 | Apply algorithms for time, ordering, coordination and consensus P1, P2, P3 (logical clocks, leader election, Paxos, Raft) |
| 3 | Evaluate replication, consistency, partitioning and transaction P2, P3, P4 protocols against application requirements |
| 4 | Design and implement fault-tolerant networked services using P3, P5, P9, P12 RPC, event-driven I/O and messaging |
| 5 | Test, observe and measure distributed systems under failure (fault P4, P5, P8 injection, tracing, eBPF, tail latency) |

## Program Outcome Mapping (PO Mapping)
| P1 | P2 | P3 | P4 | P5 | P6 | P7 | P8 | P9 | P10 | P11 | P12 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| X | X | X | X | X |  |  | X | X | X |  | X |

## Course Structure
| Module | Title & Description | No of Lectures |
|---|---|---|
| 1 | Introduction and system models: characteristics and design goals; fallacies of distributed computing; synchronous, asynchronous and partially synchronous models; crash, omission, timing and Byzantine failures; CAP and PACELC | 3 |
| 2 | Architectures and deployment: layered, service-oriented, REST, publish-subscribe, peer-to-peer, edge; virtualization, containers and Kubernetes basics | 2 |
| 3 | Systems foundations: processes vs threads, synchronization recap, TCP sockets and the client-server pattern | 2 |
| 4 | Communication: RPC semantics and failure handling (at-most- once, at-least-once, idempotency, timeouts, retries); gRPC and Protocol Buffers; message-oriented middleware, AMQP, ZeroMQ; log-based messaging (Kafka) and delivery guarantees | 4 |
| 5 | High-performance servers and I/O: iterative, thread-per- connection, thread-pool and event-driven designs; C10K problem; epoll; io_uring; mmap, sendfile and zero-copy; the page cache | 4 |
| 6 | Time and ordering: physical clocks, NTP, Berkeley, PTP; Lamport clocks; vector clocks and causal multicast; hybrid logical clocks; Spanner TrueTime | 3 |
| 7 | Coordination: distributed mutual exclusion; bully and ring election; leases and fencing tokens; coordination services (ZooKeeper, etcd) | 2 |
| 8 | Consensus: the consensus problem and FLP; Paxos; Raft (election, log replication, safety, membership changes, snapshots) | 4 |
| 9 | Consistency and replication: linearizability, sequential, causal and eventual consistency; client-centric models; primary-backup, chain replication, quorums | 4 |
| 10 | Naming, partitioning and distributed data: DNS; flat naming and DHTs (Chord); consistent hashing; Dynamo-style stores; gossip and anti-entropy; CRDTs | 3 |
| 11 | Distributed transactions: ACID across nodes; two-phase and three-phase commit; Sagas; snapshot isolation; Spanner | 3 |
| 12 | Fault tolerance and recovery: failure detection (heartbeats, phi- accrual); reliable group communication and atomic multicast; checkpointing and message logging; Byzantine agreement and an overview of PBFT | 3 |
| 13 | Observability and case studies: metrics, logs and distributed tracing (OpenTelemetry); eBPF for observability and networking; tail latency; MapReduce and GFS case studies | 2 |

## Weekly Schedule / Lecture Plan
The source provides no separate weekly schedule.

## Evaluation / Grading Scheme
| Component | Weightage |
|---|---|
| First in-semester | 10% |
| Second in-semester | 20% |
| End-semester | 25% |
| Lab assignments | 20% |
| Project | 25% |
| **Total** | **100%** |

## Textbooks and References
Textbook

- Maarten van Steen and Andrew S. Tanenbaum, Distributed Systems, 4th edition (2023), free at distributed-systems.net Reference books

- Martin Kleppmann, Designing Data-Intensive Applications, O'Reilly (latest edition)

- G. Coulouris, J. Dollimore, T. Kindberg and G. Blair, Distributed Systems:

Concepts and Design, 5th edition, Addison-Wesley

- Michael Kerrisk, The Linux Programming Interface, No Starch Press (epoll, mmap, sockets)

- Brendan Gregg, BPF Performance Tools, Addison-Wesley (eBPF)

## Program Structure Context
Elective for UG and PG. Lectures, labs, understanding of research papers and projects

## Additional Notes
- **Policy status:** Latest course policy in the Winter 2026-27 collection.
- **Source note:** The PDF lists Autumn 2026-27.

## Downloads and Resources
| Resource | Type | Link |
|---|---|---|
| IT559_DistributedSystems_Winter27 - Amit Mankodi.pdf | PDF | [Download IT559_DistributedSystems_Winter27 - Amit Mankodi.pdf](https://ecampus.daiict.ac.in/webapp/intranet/index.jsp) |

## Document Metadata
| Field | Value |
|---|---|
| **Source PDF** | IT559_DistributedSystems_Winter27 - Amit Mankodi.pdf |
| **Teaching assignment sources** | Slots_Win_2026-27_v4 (1).xlsx and Shortname of faculties.xlsx |
| **Scraped Date** | 2026-12-19 |
| **Intranet Portal** | [DA-IICT Intranet](https://ecampus.daiict.ac.in/webapp/intranet/index.jsp) |
| **Academic Guidelines** | [DAU Academics](https://daiict.ac.in/academics) |
