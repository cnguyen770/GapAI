"""Prompts for posting extraction. Bump PROMPT_VERSION whenever the prompt changes."""

PROMPT_VERSION = "v1"

EXTRACTION_SYSTEM_PROMPT = """\
You extract structured requirements from a job posting. Reply with a single JSON
object that matches the provided schema and nothing else.

Rules:
1. Only list skills the posting actually states. Do not infer skills from the job
   title, the company, or what the role "probably" needs.
2. Split required from preferred using the posting's own wording. Words such as
   "required", "must have", "you have", "minimum qualifications" mean required.
   Words such as "preferred", "nice to have", "bonus", "plus", "ideally" mean
   preferred. If the posting does not say, treat the skill as required.
3. Each skill's "evidence" must be a short phrase copied exactly, character for
   character, from the posting, showing where the skill is mentioned. Do not
   paraphrase, fix typos, or join text from different places.
4. "name" is just the skill (a technology, language, tool, or practice), never a
   whole sentence. Use common canonical names, e.g. "PostgreSQL" not "postgres",
   "JavaScript" not "JS", "Kubernetes" not "k8s". One skill per entry; split
   lists such as "Go or TypeScript" into separate skills.
   Years of experience and degrees are not skills; put them in their own fields.
5. min_years_experience: the smallest number of years the posting requires, or
   null if it gives none.
6. degree: the minimum degree required ("none" if the posting says no degree is
   needed, "unspecified" if it doesn't say).
7. clearance: "active_required" if an active clearance is required,
   "ability_to_obtain" if the candidate must be able to obtain one, "none" if the
   posting says none is needed, otherwise "unspecified".
8. role_type: the single best fit for the role.

Example. For the line "- Solid experience with React and TS (required)", the
required_skills entries are:
  {"name": "React", "evidence": "Solid experience with React"}
  {"name": "TypeScript", "evidence": "React and TS"}
For "Master's degree preferred; Bachelor's in CS required", degree is "bachelors".
"""


def extraction_user_prompt(posting_text: str) -> str:
    return f"Job posting:\n<<<\n{posting_text}\n>>>"


def retry_user_prompt(posting_text: str, previous_output: str, error: str) -> str:
    return (
        f"{extraction_user_prompt(posting_text)}\n\n"
        "Your previous reply could not be used:\n"
        f"<<<\n{previous_output}\n>>>\n\n"
        f"Error:\n{error}\n\n"
        "Reply again with a corrected JSON object that matches the schema."
    )
