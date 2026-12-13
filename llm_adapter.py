"""
llm_adapter.py — Multi-provider LLM abstraction for Apply-Nav.

Providers: Gemini 2.5 Flash → Ollama → Keyword Heuristic (always works).
"""

import json
import logging
import os
import re
from typing import Any, Dict, List, Optional

logger = logging.getLogger("apply_nav.llm")


# ─── Prompt Templates (exact per spec) ────────────────────────

SCORE_JOB_PROMPT = """You are a technical recruiter. Compare the candidate resume to the job description.
Return ONLY valid JSON with these exact keys: score (0-100 integer), matched_skills (list of strings), skill_gaps (list of strings), outreach_note (string, max 280 chars, first-person, professional).
Do not include any text outside the JSON object.

RESUME:
{resume_text}

JOB DESCRIPTION:
{job_description}"""

ANSWER_QUESTION_PROMPT = """You are helping a candidate fill in a job application form. Suggest the answer to the question below
using ONLY facts from the candidate's profile and resume.
- If OPTIONS are given, reply with exactly one option, copied word for word.
- For "how many years" questions reply with a number only, based on the resume. If the skill isn't in the resume, reply 0.
- If the answer is not in the profile/resume (e.g. visa status, willingness to relocate, salary), reply exactly: UNKNOWN
- Reply with the answer only: no explanation, no quotes.

QUESTION: {question}
OPTIONS: {options}

CANDIDATE PROFILE:
{profile_json}

RESUME:
{resume_text}"""

MAP_FORM_FIELDS_PROMPT = """You are filling out a job application form. Map the form fields to the candidate's profile data.
Return ONLY valid JSON mapping field labels to their values. Use empty string for unknown fields.

FORM FIELDS: {field_labels}

CANDIDATE PROFILE:
{profile_json}"""

EXTRACT_RESUME_PROMPT = """Extract structured information from this resume.
Return ONLY valid JSON with these exact keys: name (string), email (string), phone (string), skills (list of strings), experience_years (string), current_title (string), education (string), summary (string).

RESUME TEXT:
{resume_text}"""


REVIEW_RESUME_PROMPT = """You are an experienced recruiter and resume coach. The candidate wants to apply for this role:
TARGET ROLE: {role}
LOCATION: {location}
TODAY'S DATE: {today} (dates up to today are in the past — never flag them as future dates)

Review the resume below for that role. Be specific and practical.
Rules:
- Base every point only on what the resume actually says. Never assume experience that is not written.
- Suggestions must be things the candidate can do: reword, reorder, quantify, cut, or add real details they have.
- When a suggestion needs a fact you don't have (a number, a tool, a result), say "add if true".

Return ONLY valid JSON with exactly these keys:
match_score (0-100 integer: how well the resume fits the target role today),
summary (string, 2-3 sentences),
strengths (list of short strings),
gaps (list of short strings: what the role usually needs that the resume does not show),
missing_keywords (list of single words/short phrases recruiters search for in this role, not present in the resume),
suggestions (list of objects with keys: section (string), problem (string), fix (string)) — 4 to 10 items, most important first.

RESUME:
{resume_text}"""

IMPROVE_RESUME_PROMPT = """Rewrite the candidate's resume so it is as strong as possible for the target role, applying the accepted suggestions.

TARGET ROLE: {role}
TODAY'S DATE: {today}

STRICT TRUTH RULES (most important):
- Use ONLY facts from the original resume and the candidate's extra notes. Do not invent employers, job titles, dates, degrees, certifications, tools, skills, numbers or results.
- If a bullet would be stronger with a number you don't have, write a placeholder like [add number] so the candidate can fill it in honestly.
- Keep the candidate's real name and contact details exactly as written.

STYLE:
- One page if possible. Strong action verbs, results first, no buzzword stuffing.
- Put the skills and experience most relevant to the target role first.
- Use relevant keywords from the job market only where they are true for this candidate.

OUTPUT FORMAT (plain text, nothing else, no code fences):
# Full Name
Contact line (city | phone | email | links)
## SECTION NAME
Plain lines for text, and lines starting with "- " for bullets.
Use "### Job Title — Company | Dates" for each job or project heading.

ACCEPTED SUGGESTIONS:
{suggestions}

CANDIDATE'S EXTRA NOTES (true facts they added):
{notes}

ORIGINAL RESUME:
{resume_text}"""


# ─── Heuristic Keywords ───────────────────────────────────────

_HEURISTIC_KEYWORDS = [
    ("java", "Java"), ("spring boot", "Spring Boot"), ("spring", "Spring"),
    ("kafka", "Kafka"), ("angular", "Angular"), ("postgresql", "PostgreSQL"),
    ("docker", "Docker"), ("kubernetes", "Kubernetes"), ("rest", "REST"),
    ("microservices", "Microservices"), ("python", "Python"), ("react", "React"),
    ("node", "Node.js"), ("aws", "AWS"), ("gcp", "GCP"), ("azure", "Azure"),
    ("mongodb", "MongoDB"), ("redis", "Redis"), ("graphql", "GraphQL"),
    ("typescript", "TypeScript"), ("javascript", "JavaScript"),
    ("terraform", "Terraform"), ("jenkins", "Jenkins"), ("ci/cd", "CI/CD"),
    ("git", "Git"), ("sql", "SQL"), ("linux", "Linux"), ("agile", "Agile"),
    ("spark", "Apache Spark"), ("golang", "Go"), ("fastapi", "FastAPI"),
]


def _today() -> str:
    from datetime import date
    return date.today().strftime("%B %d, %Y")


class LLMAdapter:
    """Routes LLM calls to Gemini → Ollama → Heuristic fallback chain."""

    def __init__(self, config: Dict[str, Any], answer_cache=None):
        self._config = config.get("llm", {})
        self._user_config = config.get("user", {}) or config.get("candidate", {})
        self._provider = self._config.get("provider", "gemini")
        self._answer_cache = answer_cache
        logger.info("LLM adapter initialized: provider=%s", self._provider)

    @property
    def provider_name(self) -> str:
        return self._provider

    def has_api_key(self) -> bool:
        if self._provider == "gemini":
            return bool(self._get_gemini_key())
        if self._provider == "ollama":
            return True  # local, no key needed
        return False

    def _get_gemini_key(self) -> str:
        return (
            self._config.get("gemini_api_key", "")
            or self._config.get("gemini", {}).get("api_key", "")
            or os.environ.get("GEMINI_API_KEY", "")
        )

    def override_api_key(self, key: str) -> None:
        if "gemini" not in self._config:
            self._config["gemini"] = {}
        self._config["gemini"]["api_key"] = key
        self._config["gemini_api_key"] = key

    # ─── Job Scoring ──────────────────────────────────────────

    async def score_job(self, resume_text: str, job_description: str) -> Dict[str, Any]:
        """Score resume vs job description. Returns {score, matched_skills, skill_gaps, outreach_note}."""
        prompt = SCORE_JOB_PROMPT.format(
            resume_text=resume_text[:4000],
            job_description=job_description[:3000],
        )

        try:
            if self._provider == "gemini" and self._get_gemini_key():
                result = await self._gemini_json(prompt)
                return self._normalize_score_result(result)
            elif self._provider == "ollama":
                result = await self._ollama_call(prompt, json_mode=True)
                return self._normalize_score_result(result)
        except Exception as e:
            logger.warning("LLM scoring failed (%s): %s — using heuristic", self._provider, e)

        return self._heuristic_score(resume_text, job_description)

    def _normalize_score_result(self, result: dict) -> dict:
        """Normalize LLM score response to expected shape."""
        return {
            "score": int(result.get("score", 0)),
            "matched_skills": result.get("matched_skills", result.get("skills_matched", [])),
            "skill_gaps": result.get("skill_gaps", result.get("missing_skills", result.get("skills_missing", []))),
            "outreach_note": result.get("outreach_note", result.get("outreach", "")),
            "rationale": result.get("rationale", ""),
        }

    # ─── Answer Question ──────────────────────────────────────

    async def answer_question(self, question: str, options: List[str], resume_structured: dict,
                              use_cache: bool = True) -> str:
        """Suggest an answer for an application question.

        Returns "" when there's no AI or the profile doesn't contain the answer — the app then asks you.
        AI answers are only suggestions; they are cached only after you confirm them (see server).
        """
        if use_cache and self._answer_cache:
            cached = self._answer_cache.get(question)
            if cached:
                return cached
        if not self.ai_available():
            return ""

        resume_text = ""
        try:
            from resume_manager import get_manager
            resume_text = get_manager().get_plain_text()[:4000]
        except Exception:
            pass
        prompt = ANSWER_QUESTION_PROMPT.format(
            question=question,
            options=", ".join(options) if options else "N/A (free text)",
            profile_json=json.dumps(resume_structured, indent=2, ensure_ascii=False)[:2000],
            resume_text=resume_text or "(not available)",
        )
        try:
            if self._provider == "gemini":
                answer = await self._gemini_text(prompt)
            else:
                answer = await self._ollama_call(prompt, json_mode=False)
        except Exception as e:
            logger.warning("AI answer suggestion failed: %s", e)
            return ""
        answer = (answer or "").strip().strip('"').strip()
        return "" if not answer or answer.upper().startswith("UNKNOWN") else answer[:500]

    # Legacy method name
    async def answer_screening_question(
        self, question: str, field_type: str, options: List[str], resume_text: str
    ) -> str:
        structured = {}
        try:
            from resume_manager import get_manager
            structured = get_manager().get_structured()
        except Exception:
            pass
        return await self.answer_question(question, options, structured)

    # ─── Form Field Mapping ───────────────────────────────────

    async def map_form_fields(self, field_labels: List[str], resume_structured: dict) -> Dict[str, str]:
        """Map field labels to profile values. Returns {label: value}."""
        prompt = MAP_FORM_FIELDS_PROMPT.format(
            field_labels=json.dumps(field_labels),
            profile_json=json.dumps(resume_structured, indent=2)[:2000],
        )

        try:
            if self._provider == "gemini" and self._get_gemini_key():
                result = await self._gemini_json(prompt)
                if isinstance(result, dict):
                    return result
            elif self._provider == "ollama":
                result = await self._ollama_call(prompt, json_mode=True)
                if isinstance(result, dict):
                    return result
        except Exception as e:
            logger.warning("LLM form field mapping failed: %s", e)

        # Heuristic: match label keywords to profile fields
        return self._heuristic_map_fields(field_labels, resume_structured)

    def _heuristic_map_fields(self, field_labels: List[str], profile: dict) -> Dict[str, str]:
        mapping = {}
        pii = {
            "first name": profile.get("name", "").split()[0] if profile.get("name") else "",
            "last name": profile.get("name", "").split()[-1] if profile.get("name") else "",
            "email": profile.get("email", ""),
            "phone": profile.get("phone", ""),
            "city": "",
            "location": "",
        }
        for label in field_labels:
            ll = label.lower()
            for key, val in pii.items():
                if key in ll and val:
                    mapping[label] = val
                    break
        return mapping

    # ─── Resume Structure Extraction ──────────────────────────

    async def extract_resume_structure(self, resume_text: str) -> dict:
        """Extract structured fields from raw resume text using LLM."""
        from resume_manager import ResumeManager
        prompt = EXTRACT_RESUME_PROMPT.format(resume_text=resume_text[:5000])

        try:
            if self._provider == "gemini" and self._get_gemini_key():
                return await self._gemini_json(prompt)
            elif self._provider == "ollama":
                return await self._ollama_call(prompt, json_mode=True)
        except Exception as e:
            logger.warning("LLM resume extraction failed: %s", e)

        mgr = ResumeManager()
        return mgr._heuristic_extract(resume_text)

    # ─── Key check ────────────────────────────────────────────

    async def test_connection(self, key_override: str = "") -> Dict[str, Any]:
        """Make one tiny request to check the AI provider works. Never logs the key."""
        if self._provider == "heuristic":
            return {"ok": False, "message": "AI is turned off (Heuristic). Choose Gemini or Ollama first."}
        if self._provider == "ollama":
            import httpx
            base = self._config.get("ollama_url") or self._config.get("ollama", {}).get("base_url", "http://localhost:11434")
            model = self._config.get("ollama_model") or self._config.get("ollama", {}).get("model", "llama3.1")
            try:
                async with httpx.AsyncClient(timeout=5.0) as c:
                    tags = (await c.get(f"{base}/api/tags")).json().get("models", [])
                names = [t.get("name", "") for t in tags]
                if not any(n.split(":")[0] == model.split(":")[0] for n in names):
                    return {"ok": False, "message": f"Ollama is running but model '{model}' isn't downloaded. Run: ollama pull {model}"}
                return {"ok": True, "message": f"Ollama works with {model}."}
            except Exception:
                return {"ok": False, "message": f"Can't reach Ollama at {base}. Is it installed and running?"}

        key = key_override.strip() or self._get_gemini_key()
        if not key:
            return {"ok": False, "message": "No Gemini key yet. Paste one and click Test key."}
        model = self._config.get("gemini", {}).get("model", "") or "gemini-2.5-flash"
        try:
            from google import genai
            client = genai.Client(api_key=key)
            resp = await client.aio.models.generate_content(model=model, contents="Reply with the single word OK.")
            text = (resp.text or "").strip()
            return {"ok": True, "message": f"Key works. {model} replied “{text[:20]}”."}
        except Exception as e:
            msg = str(e)
            if "API_KEY_INVALID" in msg or "API key not valid" in msg or "PERMISSION_DENIED" in msg:
                return {"ok": False, "message": "Google says this key is not valid. Copy it again from aistudio.google.com."}
            if "RESOURCE_EXHAUSTED" in msg or "429" in msg:
                return {"ok": True, "message": "The key is valid, but today's free limit is used up. It resets daily."}
            if "NOT_FOUND" in msg or "404" in msg:
                return {"ok": False, "message": f"The key works but model '{model}' isn't available to it."}
            logger.warning("Gemini key test failed: %s", type(e).__name__)
            return {"ok": False, "message": "Couldn't reach Google. Check your internet connection and try again."}

    # ─── Career Coach: resume review & rewrite ────────────────

    def ai_available(self) -> bool:
        return (self._provider == "gemini" and bool(self._get_gemini_key())) or self._provider == "ollama"

    async def review_resume(self, resume_text: str, role: str, location: str = "") -> Dict[str, Any]:
        """Review the resume for a target role. Falls back to basic checks without AI."""
        if self.ai_available():
            prompt = REVIEW_RESUME_PROMPT.format(
                role=role, location=location or "any", resume_text=resume_text[:8000], today=_today()
            )
            try:
                if self._provider == "gemini":
                    result = await self._gemini_json(prompt)
                else:
                    result = await self._ollama_call(prompt, json_mode=True)
                return self._normalize_review(result, ai=True)
            except Exception as e:
                logger.warning("AI resume review failed (%s): %s — using basic checks", self._provider, e)
        return self._heuristic_review(resume_text, role)

    async def improve_resume(self, resume_text: str, role: str, suggestions: List[str], notes: str) -> str:
        """Return an improved resume text. Raises RuntimeError when no AI is configured."""
        if not self.ai_available():
            raise RuntimeError("No AI provider is set up. Add a Gemini key in Settings, or edit the text yourself.")
        prompt = IMPROVE_RESUME_PROMPT.format(
            role=role,
            today=_today(),
            suggestions="\n".join(f"- {s}" for s in suggestions) or "- (none selected; general improvement)",
            notes=notes.strip() or "(none)",
            resume_text=resume_text[:8000],
        )
        if self._provider == "gemini":
            text = await self._gemini_text(prompt)
        else:
            text = await self._ollama_call(prompt, json_mode=False)
        text = re.sub(r"^```\w*\s*|```\s*$", "", text.strip()).strip()
        if len(text) < 200:
            raise RuntimeError("The AI returned an unusually short resume. Please try again.")
        return text

    @staticmethod
    def _normalize_review(result: dict, ai: bool) -> Dict[str, Any]:
        def as_list(v):
            return [str(x) for x in v] if isinstance(v, list) else []

        suggestions = []
        for s in result.get("suggestions", []) or []:
            if isinstance(s, dict):
                suggestions.append({
                    "section": str(s.get("section", "")),
                    "problem": str(s.get("problem", "")),
                    "fix": str(s.get("fix", "")),
                })
            elif s:
                suggestions.append({"section": "", "problem": "", "fix": str(s)})
        try:
            score = max(0, min(100, int(result.get("match_score", 0))))
        except (TypeError, ValueError):
            score = 0
        return {
            "ai": ai,
            "match_score": score,
            "summary": str(result.get("summary", "")),
            "strengths": as_list(result.get("strengths")),
            "gaps": as_list(result.get("gaps")),
            "missing_keywords": as_list(result.get("missing_keywords")),
            "suggestions": suggestions,
        }

    def _heuristic_review(self, resume_text: str, role: str) -> Dict[str, Any]:
        """Basic, honest checks when no AI is configured."""
        text = resume_text or ""
        lower = text.lower()
        lines = [l.strip() for l in text.splitlines() if l.strip()]
        bullets = [l for l in lines if l[:1] in "-•*▪●" or re.match(r"^\d+[.)]\s", l)]
        quantified = [l for l in bullets if re.search(r"\d", l)]
        words = len(text.split())

        strengths, gaps, suggestions = [], [], []
        if re.search(r"[\w.+-]+@[\w-]+\.\w+", text):
            strengths.append("Email address is present")
        else:
            suggestions.append({"section": "Header", "problem": "No email found", "fix": "Add a professional email address at the top."})
        if re.search(r"\+?\d[\d\s\-()]{8,}\d", text):
            strengths.append("Phone number is present")
        else:
            suggestions.append({"section": "Header", "problem": "No phone number found", "fix": "Add your phone number with country code."})
        if "linkedin.com/in/" not in lower:
            suggestions.append({"section": "Header", "problem": "No LinkedIn link", "fix": "Add your LinkedIn profile URL."})
        if bullets and len(quantified) < max(2, len(bullets) // 3):
            suggestions.append({"section": "Experience", "problem": f"Only {len(quantified)} of {len(bullets)} bullets have numbers",
                                "fix": "Add real results to bullets (users, % faster, time saved, team size) — add if true."})
        if words > 900:
            suggestions.append({"section": "Overall", "problem": f"Long resume (~{words} words)", "fix": "Cut older or unrelated points; aim for one page."})
        elif words < 200:
            suggestions.append({"section": "Overall", "problem": f"Very short resume (~{words} words)", "fix": "Describe your projects and what you built in more detail."})
        if "summary" not in lower and "objective" not in lower and "profile" not in lower:
            suggestions.append({"section": "Summary", "problem": "No summary section",
                                "fix": f"Add 2-3 lines at the top saying who you are and why you fit a {role} role."})

        role_words = [w for w in re.findall(r"[a-zA-Z+#.]{3,}", role.lower()) if w not in {"senior", "junior", "and", "the", "for", "engineer", "developer"}]
        missing = [w for w in role_words if w not in lower]
        jd_skills = [disp for kw, disp in _HEURISTIC_KEYWORDS if kw in lower]
        if jd_skills:
            strengths.append("Skills found: " + ", ".join(jd_skills[:8]))
        if missing:
            gaps.append("Resume never mentions: " + ", ".join(missing))

        score = 40 + min(30, len(jd_skills) * 4) + (10 if not missing else 0) + min(20, len(quantified) * 4)
        return {
            "ai": False,
            "match_score": max(10, min(95, score)),
            "summary": "Basic checks only (no AI set up). Add a Gemini key in Settings for a full review tailored to the role.",
            "strengths": strengths,
            "gaps": gaps,
            "missing_keywords": missing,
            "suggestions": suggestions,
        }

    # ─── Gemini Provider ──────────────────────────────────────

    async def _gemini_generate(self, prompt: str, json_mode: bool) -> str:
        """Call Gemini without blocking the server (async client)."""
        from google import genai
        from google.genai import types

        model = self._config.get("gemini", {}).get("model", "") or "gemini-2.5-flash"
        client = genai.Client(api_key=self._get_gemini_key())
        config = types.GenerateContentConfig(response_mime_type="application/json") if json_mode else None
        for attempt in range(2):
            try:
                response = await client.aio.models.generate_content(model=model, contents=prompt, config=config)
                return (response.text or "").strip()
            except Exception as e:
                # Free tier allows only a few requests per minute: wait once and retry.
                if attempt == 0 and ("RESOURCE_EXHAUSTED" in str(e) or "429" in str(e)):
                    import asyncio
                    await asyncio.sleep(12)
                    continue
                raise
        return ""

    async def generate_json(self, prompt: str) -> Any:
        """Run a prompt that must return JSON (object or list) on the configured provider."""
        if self._provider == "gemini" and self._get_gemini_key():
            return await self._gemini_json(prompt)
        if self._provider == "ollama":
            return await self._ollama_call(prompt, json_mode=True)
        raise RuntimeError("No AI provider is set up.")

    async def _gemini_json(self, prompt: str) -> dict:
        """Call Gemini and parse JSON response."""
        return self._parse_json_response(await self._gemini_generate(prompt, json_mode=True))

    async def _gemini_text(self, prompt: str) -> str:
        """Call Gemini and return plain text response."""
        return await self._gemini_generate(prompt, json_mode=False)

    # ─── Ollama Provider ──────────────────────────────────────

    async def _ollama_call(self, prompt: str, json_mode: bool = False) -> Any:
        """Call Ollama local inference API."""
        import httpx

        base_url = (
            self._config.get("ollama_url", "")
            or self._config.get("ollama", {}).get("base_url", "http://localhost:11434")
        )
        model = (
            self._config.get("ollama_model", "")
            or self._config.get("ollama", {}).get("model", "llama3")
        )

        payload: dict = {"model": model, "prompt": prompt, "stream": False}
        if json_mode:
            payload["format"] = "json"

        async with httpx.AsyncClient(timeout=120.0) as client:
            resp = await client.post(f"{base_url}/api/generate", json=payload)
            resp.raise_for_status()
            data = resp.json()
            text = data.get("response", "").strip()
            if json_mode:
                return self._parse_json_response(text)
            return text

    @staticmethod
    def _parse_json_response(text: str) -> dict:
        """Strip markdown fences and parse JSON."""
        # Remove markdown code fences
        text = re.sub(r"^```(?:json)?\s*", "", text.strip(), flags=re.MULTILINE)
        text = re.sub(r"```\s*$", "", text.strip(), flags=re.MULTILINE)
        text = text.strip()
        return json.loads(text)

    # ─── Heuristic Fallback ───────────────────────────────────

    def _heuristic_score(self, resume_text: str, job_description: str) -> Dict[str, Any]:
        """Keyword-overlap heuristic for offline/no-key operation."""
        jd_lower = job_description.lower()
        resume_lower = resume_text.lower()

        matched = []
        gaps = []
        for kw, display in _HEURISTIC_KEYWORDS:
            if kw in jd_lower:
                if kw in resume_lower:
                    matched.append(display)
                else:
                    gaps.append(display)

        total = len(matched) + len(gaps)
        score = int((len(matched) / total) * 100) if total > 0 else 50
        score = max(10, min(100, score))

        return {
            "score": score,
            "matched_skills": matched,
            "skill_gaps": gaps,
            "outreach_note": "Strong match on core backend skills.",
            "rationale": "Keyword heuristic scoring. Add an LLM API key for AI-powered analysis.",
        }
