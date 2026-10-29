# Labeling guide

Each posting has its raw text in `evals/postings/<id>.txt` (git-ignored) and a
hand-written label in `evals/labels/<id>.json` (committed).

## Rules

1. Skills are concrete languages, frameworks, tools, platforms, databases and
   named practices (CI/CD, REST APIs, unit testing). Exclude soft skills and
   vague phrases.
2. Required: listed under requirements, qualifications or "must have".
   Preferred: "nice to have", "bonus", "a plus", "preferred".
3. A skill named only in the responsibilities section is preferred.
4. "X or Y" and "one of X, Y, Z": list every option in the same category.
5. A generic term with examples lists the examples; a generic term alone is
   labeled as that term (e.g. "Cloud").
6. A degree with "or equivalent experience" is still bachelors.
7. Use canonical names from `ai/app/skills.py`. If a skill is missing there, add
   it to `CANONICAL_SKILLS` (with any common aliases) before using it.
8. Clearance: if the posting does not mention a security clearance, label it
   "none". ITAR or export-control eligibility is not a clearance.
9. Code review is not labeled as a skill.
10. A skill named only in a "tech stack" or "our stack" section is preferred,
    the same as rule 3.
11. "Data structures" and "algorithms" are labeled as Data Structures and
    Algorithms when listed as requirements. Other CS concepts (concurrency,
    distributed systems, operating systems, object-oriented design) are not
    labeled.
12. AI coding assistants that are not named are labeled "AI Coding Tools".
    Named ones (Claude Code, GitHub Copilot, Cursor) are labeled by name.
13. A skill that appears as both required and preferred is listed once, as
      required.    

Held-out postings are never used to tune prompts.

## Label format

```json
{
  "id": "acme-backend-1",
  "company": "Acme",
  "role": "Backend Engineer",
  "source_url": "https://example.com/jobs/123",
  "split": "dev",
  "status": "done",
  "required_skills": ["Python", "PostgreSQL"],
  "preferred_skills": ["Kubernetes"],
  "min_years_experience": 3,
  "degree": "bachelors",
  "clearance": "none",
  "role_type": "backend",
  "notes": null
}
```

- `split`: `"dev"`, `"heldout"`, or `null` until `split` assigns one.
- `status`: `"draft"` until a human has checked every field, then `"done"`.
- `degree`: `none`, `bachelors`, `masters`, `phd`, `unspecified`.
- `clearance`: `none`, `ability_to_obtain`, `active_required`, `unspecified`.
- `role_type`: `backend`, `frontend`, `fullstack`, `ml_ai`, `data`,
  `devops_infra`, `embedded_systems`, `qa_test`, `other` (`null` only in drafts).

## Workflow

Run from `ai/`:

```sh
# 1. Add a posting. Writes a draft label: every alias-map keyword match goes into
#    preferred_skills, required_skills is empty, other fields are unset.
python -m app.evals.label add acme-backend-1 --file ~/postings/acme.txt \
    --company Acme --role "Backend Engineer" --url https://example.com/jobs/123

# 2. Edit evals/labels/acme-backend-1.json by hand: move skills to required,
#    add anything the keyword pass missed, remove false matches, fill every
#    field, then set "status": "done".

# 3. Validate.
python -m app.evals.label check

# 4. Once postings are done, assign splits. Postings already in heldout never move.
python -m app.evals.label split --heldout 10 --seed 42

python -m app.evals.label list
```
