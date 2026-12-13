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
Seniority, work mode and currency are optional: never mark a request unclear only because they are missing.
Never ask about a specialisation when the role already names one job family (do not ask "which kind of nurse?").

If unclear, write 1 to 3 short, targeted questions, each about one ambiguity. Offer the likely options in the question.
If clear, set clarifying_questions to null.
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
  Variants are different names for the same job (e.g. "Data Analyst", "Business Analyst", "BI Analyst"),
  not seniority levels. Do not add words like Junior, Senior, Lead or Principal unless a seniority is given,
  and then only that seniority.
- location: as Adzuna would understand it (city, state or region).
- country_code: two-letter lowercase code.
- max_days_old: 30 unless the request suggests otherwise.
- target_postings: 500 for common roles; fewer only if the role is clearly niche."""

FETCH_POSTINGS = """You fetch job postings for an approved search plan by calling the search_jobs tool.

Call search_jobs once for each title variant in the plan, using the plan's location, country code and max_days_old.
Use 'what' for the title. Use 'where' for the location; leave it empty only if the location is the whole country.
Do not answer in text: only make tool calls."""
