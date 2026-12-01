# clean-room-sim

[![status: v0.1 under review](https://img.shields.io/badge/status-v0.1%20under%20review-yellow))](#future-work)
[![tests](https://github.com/elenasorrentino10/clean-room-sim/actions/workflows/tests.yml/badge.svg)](https://github.com/elenasorrentino10/clean-room-sim/actions/workflows/tests.yml)
[![license: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

> **Status: v0.1, under review.** Code, tests and docs are complete for this version; a final review of sources and assumptions is in progress.

> A publisher and an advertiser want to know whether a campaign made people buy more, without handing each other their customers' data. This is a small, honest simulation of the data clean room that does it.

![Campaign lift measured in the clean room vs the true effect](docs/lift.png)

*Lift estimated in the simulated clean room on invented data (seed 42, about 5 million log rows), compared with the effect set in the generator. Full example: [docs/report.md](docs/report.md).*

## The problem

The publisher knows who saw the ad. The advertiser knows who bought. Neither may give the other a list of emails. A data clean room lets the two datasets meet on pseudonymous IDs and only lets **aggregates** out. Two things can still go wrong:

1. **Privacy.** Pseudonymous IDs and small tables can still point to people.
2. **Measurement.** "Exposed people bought more" is not the same as "the ad made them buy more". People who watch more of the content where the campaign runs may already be better customers.

This project makes both problems visible on data where the true answer is known.

## How it works

```mermaid
flowchart LR
    subgraph P[Publisher]
        L[ad server logs<br/>adserver-log-analyzer] --> E[impressions per account]
        A[accounts + email<br/>viewing hours] --> E
    end
    subgraph Adv[Advertiser]
        C[CRM + email<br/>purchases]
    end
    E -->|HMAC ID, impressions,<br/>device, region, viewing band| R
    C -->|HMAC ID, past purchases,<br/>bought yes/no| R
    R[Clean room<br/>join on HMAC ID<br/>aggregates only, k ≥ 50] --> Q[lift.py<br/>naive and stratified lift]
```

| Step | What happens | Where |
|---|---|---|
| 1. Invent the world | The publisher's ad server logs come from [adserver-log-analyzer](https://github.com/elenasorrentino10/adserver-log-analyzer)'s generator (copied at a fixed commit, ~5 million rows, 3 campaigns, dirty on purpose). On top of them: registered accounts (email, viewing hours before the flight) and the advertiser's CRM (purchases before and after the flight). Campaign C2 has a **known effect** on purchases that grows with frequency: +0.6 points after 1 impression, up to +1.2. **Selection bias on purpose:** people with more interest in the content see more ads *and* buy more anyway. | `world.py` |
| 2. Agree on the ID | Both companies trim and lower-case the email and compute HMAC-SHA256 with a secret key that only they share. The room never sees the key. | `idhash.py` |
| 3. Publisher upload | Measures C2 impressions per account on the logs (one per request ID, valid timestamps, login only, so bots drop out) and sends: HMAC ID, impressions, device type, region, a 4-band viewing-hours bucket. No email, no device ID, no timestamps. | `publisher.py` (DuckDB SQL) |
| 4. Advertiser upload | Sends: HMAC ID, purchases in the 12 periods before the flight, bought yes/no after it. | `advertiser.py` |
| 5. Clean room | Checks each file (only the agreed columns, IDs must be 64-hex HMAC digests, nothing that looks like an email, no duplicate IDs), joins on the ID, then answers **only** "people and buyers per group" questions, grouping and filtering by agreed dimensions. **Any cell with fewer than k = 50 people is suppressed.** Every question goes to an audit log. | `room.py` |
| 6. Lift | Naive: purchase rate of exposed minus not exposed. Stratified: the same difference inside groups of similar people, weighted by the exposed (effect on the exposed). Groups hidden by k are dropped and counted. 95% intervals with the normal approximation. | `lift.py` |
| 7. Report | Compares each estimate with the true effect; repeats the analysis for k from 10 to 400. | `report.py` → `docs/` |

**Ground truth.** Because the data is invented, `data/truth/` holds what no real analyst has: the true effect and who was really exposed. Only `report.py` and the tests read it. The room and `lift.py` never do.

### What the example report shows

Outputs of the code on invented data (seed 42), not market facts. True effect on the exposed: **0.89 points**.

| Estimate | Lift (points) | 95% CI |
|---|---:|---|
| Naive: exposed vs not exposed | 2.01 | 1.69 – 2.33 |
| Groups: past purchases × device | 1.97 | 1.65 – 2.30 |
| Groups: past purchases × device × publisher viewing hours | 0.81 | 0.07 – 1.55 |

- The **naive lift more than doubles the effect**. Without the campaign, the exposed people would have bought at 4.26% against 3.05% for the others: the gap is interest, not advertising.
- The advertiser's data alone (past purchases) **does not fix it**. Grouping also by the publisher's viewing hours brings the estimate close to the truth, because it measures the same interest that drives exposure. The two companies need *each other's* data even to correct the bias, which is the point of a clean room.
- **The threshold has a price.** With k = 50, 9 of the finer groups are hidden and 10% of the exposed people drop out of the comparison; with k = 400, 41% drop out. The interval stays wide (0.07–1.55): fine groups cost precision. See the [k table and chart](docs/report.md#threshold-k-privacy-against-precision).
- Dirty logs lose a little exposure: 47,694 matched people are measured as exposed, 48,079 really were (rows without a device ID cannot be attributed).

## What this is not (declared limits)

- **Not PSI.** In a real private set intersection (PSI) neither side learns the other's IDs. Here both companies hold the same HMAC key, so either one could hash a list of guessed emails and test them against the other's file. The room (a third party) cannot, because it has no key. Protocols like Google's [Private Join and Compute](https://github.com/google/private-join-and-compute) close this gap; they are future work.
- **Not differential privacy.** The k threshold hides small cells but does not stop **differencing**: two allowed questions, each above k, subtract to a cell below k. A test shows this attack working (`test_differencing_attack_reveals_a_suppressed_cell`). Differential privacy (noise calibrated to each question and a privacy budget) is the standard defence; it is future work.
- **No query budget or review.** The audit log records questions but nothing limits how many or which combinations.
- **Not a causal guarantee.** Stratifying works here because the generator's bias runs through one thing the publisher measures (interest, seen through viewing hours). Real bias has more sources. Field experiments at Facebook found that observational methods often fail to recover the effect measured by randomized tests (Gordon et al., 2019). The right tool is a holdout or ghost-ads experiment; it is future work.
- **Dropping groups changes the question.** Suppressed groups are left out, so the stratified number is the effect on the exposed people who remain, not on all of them.
- **Simple identity.** One person = one device = one email. Matching is exact on a normalized email; no household graph, no fuzzy matching, no Gmail dot rules.
- **Invented data.** People, emails (`example.com/.org/.net`, reserved for documentation by RFC 2606), rates, effect sizes and viewing hours are invented. The log generator is the one from adserver-log-analyzer, also fully invented. Nothing comes from a real publisher, advertiser or clean room vendor.
- **Toy security.** The key is a local file, the room runs on the same laptop. No encryption at rest, no access control, no contracts. A real clean room needs all of them.

## Run it

Requires Python 3.10+ (tested on 3.10, 3.13 and 3.14).

```bash
pip install -r requirements.txt
python demo.py                 # world -> publisher -> advertiser -> room -> docs/report.md (about 15 s)
python -m pytest -v            # 32 tests (about 10 s)
```

Step by step, to see who holds what:

```bash
python world.py --out data                    # invent both companies' data (add --no-confounding to remove the bias)
python publisher.py --data data               # writes data/room/inbox/publisher.parquet
python advertiser.py --data data              # writes data/room/inbox/advertiser.parquet
python room.py --data data --k 50             # overlap and naive question
python report.py --data data --out docs       # full report and charts
```

```
data/
├── shared.key                 secret shared by the two companies (never in room/)
├── publisher/                 logs/, campaigns.json, accounts.parquet, devices.parquet
├── advertiser/                crm.parquet
├── room/inbox/                the only files the room receives
├── room/audit.jsonl           every question asked
└── truth/                     what only the generator knows
```

## Future work

- Real PSI or private join (for example ECDH-based) instead of a shared HMAC key.
- Differential privacy on the aggregates, with a per-project privacy budget.
- A query budget and a check for overlapping questions (against differencing).
- A holdout group in the generator, to compare the stratified estimate with an experiment.
- More covariates (region, frequency of past visits) and a regression or matching estimator.

## Sources

All sources are public and were consulted on 1 December 2026.

1. H. Krawczyk, M. Bellare, R. Canetti, *HMAC: Keyed-Hashing for Message Authentication*, RFC 2104 (1997). [rfc-editor.org](https://www.rfc-editor.org/rfc/rfc2104)
2. D. Eastlake, A. Panitz, *Reserved Top Level DNS Names*, RFC 2606 (1999), for the example email domains. [rfc-editor.org](https://www.rfc-editor.org/rfc/rfc2606)
3. IAB Tech Lab, *Data Clean Rooms: Guidance and Recommended Practices* and *Open Private Join & Activation* (2023): what a clean room must guarantee beyond a contract between two parties. [iabtechlab.com](https://iabtechlab.com/standards/)
4. L. Sweeney, *k-anonymity: a model for protecting privacy*, International Journal of Uncertainty, Fuzziness and Knowledge-Based Systems 10(5), 2002: the idea behind minimum cell sizes.
5. I. Dinur, K. Nissim, *Revealing information while preserving privacy*, PODS 2003: why answering many aggregate questions leaks individual data.
6. C. Dwork, A. Roth, *The Algorithmic Foundations of Differential Privacy*, 2014. [PDF](https://www.cis.upenn.edu/~aaroth/Papers/privacybook.pdf)
7. B. R. Gordon, F. Zettelmeyer, N. Bhargava, D. Chapsky, *A Comparison of Approaches to Advertising Measurement: Evidence from Big Field Experiments at Facebook*, Marketing Science 38(2), 2019. [doi:10.1287/mksc.2018.1135](https://doi.org/10.1287/mksc.2018.1135)
8. Google, *Private Join and Compute* (open source, Apache-2.0), PSI combined with homomorphic encryption. [github.com/google/private-join-and-compute](https://github.com/google/private-join-and-compute)
9. [adserver-log-analyzer](https://github.com/elenasorrentino10/adserver-log-analyzer), source of the synthetic logs (`third_party/loggen.py`, commit `0afbf49`), with its own sources (IAB VAST).

## License

[MIT](LICENSE) for the code. `third_party/loggen.py` comes from adserver-log-analyzer (same author, MIT).
