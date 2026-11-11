# Phase 2 baselines (prompt v1, dev split, 20 postings x 3 runs)

| Metric | Groq `openai/gpt-oss-20b` | Ollama `qwen2.5:7b` |
|---|---|---|
| Skill F1 | 0.757 (0.750-0.767) | 0.396 (0.396-0.396) |
| Skill precision / recall | 0.70 / 0.83 | 0.37 / 0.43 |
| Strict F1 (name + category) | 0.670 | 0.305 |
| Category accuracy | 0.886 | 0.769 |
| Years / degree accuracy | 0.83 / 0.88 | 0.90 / 0.95 |
| Clearance accuracy | 0.817 (not meaningful, see below) | 1.00 (not meaningful, see below) |
| Role type accuracy | 0.683 | 0.450 |
| Mean request latency | 0.9 s (n=3, see below) | 8.1 s (n=60) |

Results: `results/20261022T234945Z_groq_openai-gpt-oss-20b_v1.json`,
`results/20261023T000212Z_ollama_qwen2.5-7b_v1.json`.

## Findings

- **Groq F1 went from 0.65 to 0.76 for two reasons, not scoring fixes alone.**
  - Normalizer fixes (suffix stripping, new aliases) re-scored offline on the same cached output
    took F1 from 0.652 to 0.742. That re-score still counted the 3 postings that failed schema
    validation as misses.
  - Schema salvage then recovered those 3 postings in the next run, adding the last ~0.015
    (0.742 to 0.757).
- **Schema failures:** the first Groq run (before salvage existed) had a 16.9% schema failure rate
  and 3 postings that failed on every attempt. Salvage recovered all 3 of 3 in the next run, each on
  its first attempt. That is a small sample.
- **Clearance is not meaningful on the dev split.** Every one of the 20 dev labels is `"none"`, so a
  model that always answers `"none"` scores 1.00. That is why qwen gets 1.00. Prompt v1 still
  tells the model to answer `"unspecified"` when clearance isn't mentioned, while LABELING.md rule 8
  now says `"none"`, so Groq loses points for following its prompt. Groq's move from 0.15 to 0.817
  came from relabeling alone: the same cached predictions were re-scored against the new labels.
  The claim that qwen's structured fields are more accurate does not hold for clearance. The metric
  will mean something only once some dev postings mention a clearance.
- **Latency:** the Groq 0.9 s figure is the mean of only 3 requests: the 3 postings fetched fresh
  in that run (also the 3 repaired ones). The other 57 came from the old cache, which has no
  per-request timing. **Groq request latency will be re-measured on the next fresh (uncached)
  run.** The earlier 11 s Groq figure included rate-limit waits and retries, so it is not comparable
  with either. qwen's 8.1 s is measured over all 60 requests.
- **Groq error patterns:** over-extracts concepts as skills, misses Data Structures & Algorithms
  about 40% of the time, and puts tech-stack lines in `required`.
- **qwen error patterns:** copies whole sentences as skill names. Better on years and degree.
- **Variance:** qwen output is identical across all 3 runs (0.396). Groq ranges 0.750-0.767.
- **Held-out:** the 10 held-out postings were not run or used for any decision above.

## Label decisions (made on dev)

- Clearance not mentioned means `"none"` (LABELING.md rule 8).
- Code review is not a skill.

## Next: prompt v2 targets (tune on dev only)

1. Short canonical skill names, not sentences.
2. One skill per item.
3. No concepts or soft skills.
4. Explicit Data Structures & Algorithms rule.
5. Tech-stack lines go in `preferred`, not `required`.
6. Role type definitions.
7. Clearance not mentioned means `"none"` (LABELING.md rule 8), replacing `"unspecified"`.
8. One worked example.

Bump `PROMPT_VERSION` to v2 with the prompt change.

## Held-out results (10 postings x 3 runs)

| Metric | Groq v1 | Groq v2 | qwen v1 | qwen v2 |
|---|---|---|---|---|
| Skill F1 | 0.726 (0.713-0.733) | 0.850 (0.848-0.852) | 0.521 (0.504-0.550) | 0.683 (0.681-0.683) |
| Skill precision | 0.636 | 0.869 | 0.486 | 0.602 |
| Skill recall | 0.845 | 0.832 | 0.561 | 0.788 |
| Strict F1 (name + category) | 0.708 | 0.848 | 0.408 | 0.502 |
| Category accuracy | 0.975 | 0.997 | 0.783 | 0.736 |
| Years accuracy | 0.90 | 0.90 | 1.00 | 1.00 |
| Degree accuracy | 1.00 | 0.90 | 1.00 | 1.00 |
| Clearance accuracy | 0.733 | 1.00 | 0.90 | 0.90 |
| Role type accuracy | 0.50 | 0.867 | 0.50 | 0.70 |
| Mean request latency | 1.23 s (n=30) | 1.22 s (n=30) | 10.0 s (n=30) | 9.2 s (n=30) |

Results: `results/20261029T044050Z_groq_openai-gpt-oss-20b_v1.json`,
`results/20261029T045210Z_groq_openai-gpt-oss-20b_v2.json`,
`results/20261029T050157Z_ollama_qwen2.5-7b_v1.json`,
`results/20261029T051843Z_ollama_qwen2.5-7b_v2.json`.

All four runs were fresh (0 cached responses, 0 failures), so the latency figures cover every
request. The Groq figures are the re-measurement promised above.

- **Held-out was not used for tuning.** Prompt v2 was written and tuned on dev only; these runs
  were made after v2 was fixed and no prompt or label was changed because of them.
- **Small sample.** Held-out has 10 postings, so one posting is 10% of every per-posting field
  metric (years, degree, clearance, role type). A 0.10 move is one posting.
- **Clearance is only meaningful here.** All 20 dev labels are `"none"`; the 3 postings that mention
  a clearance (`"ability_to_obtain"`) are all in held-out. Groq v2's 1.00 is the first clearance
  number that tests anything.

## Known issues

- **Groq v2 degree regression on one held-out posting.** `astera-applied-ai` is labeled
  `bachelors`; v2 predicts `unspecified` on all 3 runs (v1 got it right). That one posting is the
  whole drop from 1.00 to 0.90.
- **"APIs" predicted as "backend APIs" or "business APIs".** The labeled skill `APIs` gets a
  qualified name instead (`backend APIs` on `amplitude-swe1`, `business APIs` on
  `astera-applied-ai` under v1). Under Groq v2, `APIs` recall on held-out is 0.00 (support 3).
  The normalizer does not map these to `APIs`.
- **qwen category accuracy drops under v2.** Held-out 0.783 to 0.736, dev 0.769 to 0.754, while
  skill F1 improves. This is why qwen's strict F1 gains less than its skill F1.
- **Groq CI/CD and Agile recall drop on dev under v2.** CI/CD 0.78 to 0.56 (support 9), Agile 0.50
  to 0.17 (support 4). Likely a side effect of the v2 "no concepts" rule. Any fix must be tuned on
  dev only.

# Retrieval and answers (Phase 5)

All numbers below come from the files in `results/`. Answers use Groq `openai/gpt-oss-20b`.

## Setup

- **Retrieval:** `hybrid` = vector top 50 + full-text top 50, fused with reciprocal rank fusion
  (k=60). `vector` = cosine distance only.
- **Chunks:** size 400, overlap 100 (197 chunks). Embeddings: `nomic-embed-text` (768-d).
- **Questions:** 39 in `retrieval/questions.jsonl`: 27 dev / 12 held-out. 25 dev and 11 held-out
  are answerable; the rest are `unanswerable` and are excluded from hit@k / recall@k / MRR.
- Runs use `external_only` and collapse chunks to postings in rank order.

## Dev sweep: before vs after the full-text fix

The fix changed the full-text query to OR the question's lexemes (after dropping a domain
stoplist), so most questions now get full-text candidates.

| Chunk size | Mode | Recall@5 before | MRR@5 before | Recall@5 after | MRR@5 after |
|---|---|---|---|---|---|
| 400 | vector | 0.980 | 0.907 | 0.980 | 0.907 |
| 400 | hybrid | 0.980 | 0.927 | **1.000** | **0.980** |
| 800 | vector | 0.887 | 0.853 | 0.887 | 0.853 |
| 800 | hybrid | 0.887 | 0.833 | 0.967 | 0.970 |
| 1200 | vector | 0.753 | 0.780 | 0.753 | 0.780 |
| 1200 | hybrid | 0.793 | 0.800 | 0.980 | 1.000 |

Full-text coverage (questions with at least one full-text candidate) after the fix: **25/27**
(0.926), the same at every chunk size. The pre-fix result files do not record coverage (the field
was added with the fix), so the "before" figure is not in `results/`.

Vector rows are identical before and after, as expected: the fix only touches full-text.

**Why chunk size 400:** the sweep picks the winner by dev recall@5 (ties broken by MRR@5). After
the fix, hybrid at 400 has recall@5 1.000, ahead of 1200 (0.980) and 800 (0.967). 1200 has the best
MRR@5 (1.000 vs 0.980), but recall comes first. 400 is also clearly the best size for vector alone
(0.980 vs 0.887 and 0.753), so it is the safer choice if full-text finds nothing for a question.

Results (before): `results/20261029T20291{1,2,3,4}Z_retrieval_dev_*.json`.
Results (after): `results/20261029T20374{0,1,2}Z_retrieval_dev_*.json` and
`results/20261029T203739Z_retrieval_dev_vector_size400_overlap100.json`.

## Dev answers: ask-v1 vs ask-v2, k=5 vs k=10

Hybrid retrieval, chunk size 400, 27 dev questions (25 answerable, 2 unanswerable).

| Metric | ask-v1 k=5 | ask-v1 k=10 | ask-v2 k=5 | ask-v2 k=10 |
|---|---|---|---|---|
| Citation coverage (all sentences) | **78.6%** (33/42) | 68.9% (31/45) | 70.8% (34/48) | 67.3% (33/49) |
| Citation coverage (no list intros) | **97.1%** (33/34) | 91.2% (31/34) | 91.9% (34/37) | 89.2% (33/37) |
| List intros excluded | 8 | 11 | 11 | 12 |
| Invalid citations | 0 | 0 | 0 | 0 |
| Abstention on unanswerable | 100% | 100% | 100% | 100% |
| False abstention (answerable) | 4.0% | 4.0% | 4.0% | 4.0% |
| Relevant posting cited | 100% | 100% | 100% | 100% |

**Why ask-v1 with k=5:** abstention, false abstention, invalid citations and relevant-posting
citation are identical in all four settings, so the choice comes down to citation coverage, and
ask-v1 k=5 is best on both measures. k=10 adds list intros and uncited sentences without fixing
anything. ask-v2 (answer partially and say what is missing) writes more sentences but did not
reduce false abstention: the one false abstention (q28) remains under v2.

An earlier ask-v1 k=5 run made before the full-text fix (`results/answers_20261029T203231Z.md`)
had 70.6% coverage (24/34, no intro split yet) and 16.0% false abstention.

Results: `results/answers_20261029T204038Z_ask-v1_k5.md`,
`results/answers_20261029T204434Z_ask-v1_k10.md`, `results/answers_20261029T204738Z_ask-v2_k5.md`,
`results/answers_20261029T212830Z_ask-v2_k10.md`.

## Held-out results

Run once, after chunk size, retrieval mode and ask prompt were frozen on dev. Nothing was changed
because of these runs.

**Held-out has only 11 answerable questions, so a difference of one question is not meaningful.**
One question is 0.09 of hit@k or MRR.

Retrieval (chunk size 400, 11 answerable of 12):

| Metric | vector | hybrid |
|---|---|---|
| Recall@3 | 0.909 | 0.932 |
| Recall@5 | 0.932 | 1.000 |
| Recall@10 | 1.000 | 1.000 |
| MRR@5 | 0.894 | 1.000 |
| Hit@5 | 1.000 | 1.000 |
| MRR@5, semantic (n=3) | 0.778 | 1.000 |
| Full-text coverage | — | 11/12 |

Answers (ask-v1, hybrid, k=5, 11 answerable + 1 unanswerable):

| Metric | Value |
|---|---|
| Citation coverage (all sentences) | 71.4% (15/21) |
| Citation coverage (no list intros) | 100.0% (15/15; 6 list intros excluded) |
| Invalid citations | 0 |
| Abstention on unanswerable | 100% (1/1) |
| False abstention (answerable) | 0.0% |
| Relevant posting cited | 100% |

Results: `results/20261111T041627Z_retrieval_heldout_vector_size400_overlap100.json`,
`results/20261111T041627Z_retrieval_heldout_hybrid_size400_overlap100.json`,
`results/answers_20261111T041739Z_ask-v1_k5.md`.

## Known issues

- **q28 (FPGA / physics simulations) abstains in every setting.** All five dev answer runs return
  the abstention sentence, even though retrieval ranks the relevant posting (`muon-entry`) first in
  both vector and hybrid. It is the whole 4.0% dev false-abstention rate.
- **q28 is in dev, not held-out.** Held-out's 0.0% false abstention says nothing about it.
- **List-intro and headline sentences are uncited.** Lines like "The following postings mention
  Spring Boot:" carry no citation by design, so coverage is reported both with and without list
  intros. Headline sentences that name the answer before the list are not detected as intros; the
  one remaining uncited sentence in dev ask-v1 k=5 is one of these (q19).
- **Hybrid is slightly worse than vector on semantic questions at size 400 on dev:** MRR@5 0.917 vs
  1.000 (n=6; q34 drops from rank 1 to rank 2). This does not show up on held-out (1.000 vs
  0.778, n=3).
- **`chunks.rebuild` and the worker can collide.** Running `python -m app.chunks.rebuild` while the
  worker is processing postings can conflict with the worker's writes; stop the worker first.
- **Near-duplicate postings pass hash dedupe.** `content_hash` only catches identical clean text;
  Twitch is in the DB twice.
- **`extraction_ms` includes rate-limit waits**, so it is not pure model latency.
- **`POST /postings` takes ~5 s when Redis is down** because of the Redis client timeout. The row
  is still saved as `pending` and the republisher picks it up.
