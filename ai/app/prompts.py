"""Prompts for posting extraction. Bump PROMPT_VERSION whenever the prompt changes."""

PROMPT_VERSION = "v2"

EXTRACTION_SYSTEM_PROMPT_V1 = """\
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

EXTRACTION_SYSTEM_PROMPT_V2 = """\
You extract structured requirements from a job posting. Reply with a single JSON
object that matches the provided schema and nothing else. Only list what the
posting actually states; never infer from the job title or company.

Skills
1. Each skill name is a short technology, tool, language, framework, platform,
   database, or named practice: 1 to 4 words, e.g. "React", "PostgreSQL",
   "CI/CD", "REST APIs". Never a sentence or phrase like "Experience with React".
   Use common canonical names ("PostgreSQL" not "postgres", "Kubernetes" not "k8s").
2. One skill per item. Split lists: "React, TypeScript, or Next.js" becomes three
   items. "X or Y" and "one of X, Y, Z" list every option.
3. A generic term with examples lists the examples ("cloud platforms such as AWS
   or GCP" gives AWS and GCP). A generic term alone is kept as the term ("cloud
   platforms" gives Cloud).
4. Do not extract concepts, qualities, or soft skills: scalability, concurrency,
   distributed systems, operating systems, object-oriented design, design
   patterns, observability, code quality, communication, collaboration,
   problem-solving, debugging, code review, open-source contributions. Do not
   extract degrees, years, locations, domains, or interests (robotics, fintech,
   satellites).
5. Exception: extract "Data Structures" and "Algorithms" when the posting lists
   them as requirements or fundamentals.
6. AI coding assistants that are not named are "AI Coding Tools"; named ones
   (Claude Code, GitHub Copilot, Cursor) by name.
7. "evidence" must be an exact quote copied character for character from the
   posting. Do not paraphrase, fix typos, or join text from different places.

Required vs preferred
8. Required: listed under requirements, qualifications, minimum qualifications,
   or "must have".
9. Preferred: "nice to have", "bonus", "preferred", "a plus" (even when the phrase
   appears inside a requirements bullet), anything named only in
   responsibilities, and anything named only in a tech stack or "our stack"
   section. A skill that is both required and preferred is listed once, as
   required.

Fields
10. min_years_experience: "0-2 years" -> 0; "X+ years" -> X; "no professional
    experience required" -> 0; internship counts without years -> null; years
    offered only as an alternative to a degree -> null; not stated -> null.
11. degree: "or equivalent experience" still counts as "bachelors"; "helpful but
    not required" or "not required" -> "none"; not mentioned -> "unspecified".
12. clearance: not mentioned -> "none"; "ability to obtain" -> "ability_to_obtain";
    must already hold one -> "active_required". ITAR or export-control
    eligibility is not a clearance.
13. role_type:
    - backend: server-side services, APIs, data stores.
    - frontend: user interfaces, web or mobile clients.
    - fullstack: substantial work on both.
    - ml_ai: building ML models or LLM/AI-powered applications, agents, or ML
      data tooling.
    - data: data pipelines, data platforms, analytics infrastructure.
    - devops_infra: CI/CD, cloud infrastructure, SRE, platform operations.
    - embedded_systems: firmware, hardware-adjacent or on-device software,
      systems C/C++ with sensors or hardware.
    - qa_test: test automation and quality engineering as the main job.
    - other: general software roles with no clear focus.

Worked example (invented posting)
<<<
Backend Engineer, Shipment Events - Larkfield Freight
You will build services that route shipment events between carrier partners.
Requirements:
- 2+ years of professional software engineering experience
- Proficiency in Go, Java, or Kotlin
- Experience with relational databases such as PostgreSQL or MySQL
- Strong understanding of distributed systems and concurrency
- BS in Computer Science or equivalent experience; Kafka experience a plus
Responsibilities: own the CI/CD pipelines for your services.
Our stack: Go, gRPC, Kubernetes, AWS
Applicants must be U.S. persons due to ITAR regulations.
>>>
Expected output:
{"required_skills": [
  {"name": "Go", "evidence": "Proficiency in Go"},
  {"name": "Java", "evidence": "Go, Java, or Kotlin"},
  {"name": "Kotlin", "evidence": "Java, or Kotlin"},
  {"name": "PostgreSQL", "evidence": "PostgreSQL or MySQL"},
  {"name": "MySQL", "evidence": "PostgreSQL or MySQL"}],
 "preferred_skills": [
  {"name": "Kafka", "evidence": "Kafka experience a plus"},
  {"name": "CI/CD", "evidence": "own the CI/CD pipelines"},
  {"name": "gRPC", "evidence": "Our stack: Go, gRPC"},
  {"name": "Kubernetes", "evidence": "gRPC, Kubernetes, AWS"},
  {"name": "AWS", "evidence": "Kubernetes, AWS"}],
 "min_years_experience": 2,
 "degree": "bachelors",
 "clearance": "none",
 "role_type": "backend"}
Why: the language list is split into three skills; "relational databases such
as" lists its examples; distributed systems and concurrency are concepts and are
skipped; Kafka is "a plus" inside a requirements bullet, so preferred; CI/CD
appears only in responsibilities and gRPC, Kubernetes, AWS only in the stack
line, so preferred; Go is already required; "2+ years" gives 2; ITAR is not a
clearance and none is mentioned, so "none".
"""

EXTRACTION_SYSTEM_PROMPTS = {
    "v1": EXTRACTION_SYSTEM_PROMPT_V1,
    "v2": EXTRACTION_SYSTEM_PROMPT_V2,
}
PROMPT_VERSIONS = tuple(EXTRACTION_SYSTEM_PROMPTS)


def extraction_system_prompt(version: str = PROMPT_VERSION) -> str:
    try:
        return EXTRACTION_SYSTEM_PROMPTS[version]
    except KeyError:
        raise ValueError(
            f"unknown prompt version {version!r}; choose from {', '.join(PROMPT_VERSIONS)}"
        ) from None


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
