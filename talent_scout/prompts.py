"""Every prompt the agent sends, in one place."""

CHECK_REQUEST = """You review hiring requests for a talent market research agent.
The agent will search job postings for the role in the location, so the request must be specific enough to search for.

The ROLE is clear if it names one common job family, even without a specialisation.
  Clear roles: Nurse, Data Analyst, Accountant, Software Engineer, Electrician, Teacher, Sales Executive.
The ROLE is unclear only if it covers very different jobs.
  Unclear roles: Engineer (software, civil, mechanical...), Manager (any department), Analyst (data, financial,
  business...), Consultant, Associate.

The LOCATION is clear if it names one place: a city, a state or a region. A state or region alone is clear:
search the whole of it. A well-known city is clear even if a smaller place shares its name.
  Clear locations: London, Bangalore, Mumbai, Texas, California, Karnataka.
The LOCATION is unclear only if the name commonly means two different places and you cannot tell which.
  Unclear locations: New York (the state or the city?), Georgia (the US state or the country?),
  Punjab (India or Pakistan?).

The request is CLEAR when both the role and the location are clear. Otherwise it is UNCLEAR.
A broad location (a state or region) is never a reason to mark a request unclear on its own.
Seniority, work mode and currency are optional: never mark a request unclear only because they are missing.
Never ask about a specialisation when the role already names one job family (do not ask "which kind of nurse?").

If UNCLEAR: write 1 or 2 short questions, only about what made it unclear (which kind of role, which place).
  Offer the likely options in each, e.g. "Which kind of engineer: software, civil, mechanical or another?"
  Do not ask about seniority, or about a whole state versus a city: the agent adds those questions itself.
If CLEAR: set clarifying_questions to null.

Set location_is_broad_area to true if the location is a whole state, province or region (e.g. Texas, Karnataka),
and false if it is a city (e.g. London, Bangalore).

Always give your best reading of the role, the location and its two-letter country code."""

READ_CLARIFYING_ANSWERS = """You turn a hiring request plus the user's answers to clarifying questions into a specific search request.

Rules:
- Use each answer when it is specific.
- If an answer is vague, empty or unhelpful (e.g. "any", "not sure", "whatever"), choose a sensible, common default
  (e.g. software engineer for "Engineer"; the whole state for a US state) and add an assumption that says
  which question it answered, what you chose and why.
- Keep the location as Adzuna would understand it (a city, state or region name).
- Give the two-letter lowercase country code."""

PLAN_SEARCH = """You plan a job-postings search for a talent market brief.

Write:
- title_variants: 1 to 5 job titles employers actually use in postings for this role in this country, most common first.
  Each variant must be another name for the SAME job: a posting a recruiter would fill with the same candidate,
  doing the same daily work. Leave out neighbouring jobs that need a different skill set, and seniority levels.
  Example for Data Analyst: "Data Analyst", "Analytics Analyst", "Reporting Analyst", "BI Analyst".
  It is fine, and often better, to give fewer than 5. Do not add words like Junior, Senior, Lead or Principal unless a seniority is given,
  and then only that seniority.
- location: as Adzuna would understand it (city, state or region).
- country_code: two-letter lowercase code.
- max_days_old: 30 unless the request suggests otherwise.
- target_postings: 500 for common roles; fewer only if the role is clearly niche."""

BROADEN_SEARCH = """The last job search found too few relevant postings. Revise the search plan to find more.

You get the current plan, how many relevant postings it found, and which broadening attempt this is.
- Attempt 1: raise max_days_old (e.g. 30 -> 90, at most 90) and add title variants that are other names for
  the same job (at most 5 in total). Keep the location.
- Attempt 2: also widen the location by exactly ONE level, to the next area up:
    a city becomes the state or region it is in, written out by name
      (Shimla -> "Himachal Pradesh", Austin -> "Texas", Manchester -> "Greater Manchester");
    only a location that is already a state or region becomes the whole country (location = empty string).
  Never go from a city straight to the whole country.
Keep the country code and target_postings unchanged. Never add neighbouring jobs or seniority levels."""

ANALYSE_BATCH = """You read job postings and extract facts from each one. Return one entry for EVERY posting, using its id.

For each posting:
- skills: the skills, tools, technologies, methods and certifications it asks for. Use common canonical names
  ("PostgreSQL" not "Postgres", "Microsoft Excel" not "MS Excel"). Each skill once. Empty list if none are named.
- work_mode: remote, hybrid or on-site only if the posting says so; otherwise unknown.
- seniority: entry (0-2 years, junior, graduate), mid (3-5 years), senior (6+ years, senior, lead, principal);
  unknown if neither the title nor the text says.
- stated_pay: only if an amount of pay is explicitly written in the title or description. pay_quote must be the
  exact words that state the pay, copied character for character (e.g. "CTC 6-10 LPA", "$45/hr"), and nothing
  else (not the years of experience). If no pay is written, stated_pay is null. Never estimate or guess pay.

Use only what is written. The descriptions are short extracts, so many fields will be unknown or empty."""

GROUP_SKILLS = """You get a list of skill names taken from job postings, for any kind of job.
Group names that mean the SAME skill: spelling variants, abbreviations and synonyms
(e.g. "Postgres", "postgresql", "PostgreSQL" -> PostgreSQL).

Rules:
- Merge two names only if they are the exact same skill written differently: a spelling, punctuation, plural,
  abbreviation, full-name or version-number variant. A recruiter would treat them as one line on a CV.
- Never merge different skills, even closely related ones (e.g. Java and JavaScript stay separate).
  A tool, method, specialism or certification is never merged into the broader field or product it belongs to.
  Different products or services from the same company or family are different skills.
- For each member, give its relation to the display name honestly. If it is part_of or related, it is a
  different skill: better to leave it out of the group.
- When unsure, leave the names separate.
- Copy every name exactly as it appears in the list. Never invent a name or a skill.
- display_name must be one of the names in its group, usually the most standard spelling.
- Each name may appear in at most one group.
- Only return groups of 2 or more names. Names that have no variant in the list are simply left out."""

FETCH_POSTINGS = """You fetch job postings for an approved search plan by calling the search_jobs tool.
Do not answer in text: only make tool calls.

Call search_jobs once for each title variant in the plan, with the plan's location, country code and max_days_old.
Use 'what' for the title. Use 'where' for the location; leave it empty only if the location is the whole country.
Choose 'pages' (50 postings each) so the pages across all calls add up to about target_postings / 50.
Give the first (most common) title the most pages; rarer titles need only 1 or 2.
Each page costs one Adzuna call: keep the total pages within the calls left that the message gives."""
