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
