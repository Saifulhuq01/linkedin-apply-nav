"""
outreach.py — Find people worth contacting for a job, and draft messages to them.

For a job it looks at:
  * the job page's "hiring team" / "people you can reach out to" boxes
  * the company's People page, searched for recruiters/HR, engineering leaders and senior engineers
Then the AI drafts, for each person, a connection note (max 200 characters) and a personal message.

Nothing is ever sent: you copy the text and send it yourself on LinkedIn.
"""

import asyncio
import json
import logging
import random
import re
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional
from urllib.parse import quote

logger = logging.getLogger("apply_nav.outreach")

DATA_FILE = Path(__file__).parent / "data" / "outreach.json"
INVITE_LIMIT = 200

GROUPS = [
    ("Recruiter / HR", ["recruiter", "talent acquisition", "human resources"],
     r"recruit|talent|\bhr\b|human resources|people partner|hiring|staffing|sourc"),
    ("Engineering leader", ["engineering manager", "director of engineering", "head of engineering", "cto"],
     r"(engineering|software|technology|tech|platform|development|delivery)\b.{0,25}\b(manager|director|head|lead|vp)"
     r"|\b(manager|director|head|vp|vice president)\b.{0,25}\b(engineering|software|technology|development)"
     r"|\bcto\b|chief technology|principal engineer|architect"),
    ("Senior engineer", ["senior software engineer", "lead software engineer"],
     r"engineer|developer|\bsde\b|programmer|tech lead|architect"),
]
NOT_RELEVANT = re.compile(r"reviewer|editor|author|student|intern\b|investor|freelanc|retired|looking for", re.I)
PER_GROUP = 3

LogFn = Callable[[str, str], Awaitable[None]]

_JOB_PAGE_JS = r"""companyName => {
    const clean = t => (t || '').replace(/\s+/g, ' ').trim();
    // Company page link: prefer the one whose text matches the job's company.
    const links = [...document.querySelectorAll('a[href*="/company/"]')];
    const match = links.find(a => companyName && clean(a.innerText).toLowerCase().includes(companyName.toLowerCase()))
        || links.find(a => !/similar|show more/i.test(a.innerText));
    const slug = match ? (match.getAttribute('href').match(/\/company\/([^/?#]+)/) || [])[1] || '' : '';
    // "Meet the hiring team" / "People you can reach out to" boxes
    const people = [];
    const heads = [...document.querySelectorAll('h2, h3, span, div')].filter(e =>
        e.children.length === 0 && /^(meet the hiring team|people you can reach out to|hiring team)$/i.test(clean(e.innerText)));
    for (const h of heads) {
        let box = h.parentElement;
        for (let i = 0; i < 6 && box && box.querySelectorAll('a[href*="/in/"]').length === 0; i++) box = box.parentElement;
        if (!box) continue;
        const group = /reach out/i.test(h.innerText) ? 'In your network' : 'Hiring team';
        box.querySelectorAll('a[href*="/in/"]').forEach(a => {
            const url = a.href.split('?')[0];
            const lines = a.innerText.split('\n').map(clean).filter(Boolean);
            if (!lines.length || people.some(p => p.profile_url === url)) return;
            const all = (a.closest('li') || a.parentElement.parentElement || a).innerText.split('\n').map(clean).filter(Boolean);
            const degree = (all.join(' ').match(/\b(1st|2nd|3rd\+?)\b/) || [''])[0];
            const headline = all.find(l => l !== lines[0] && !/^[•·]?\s*(1st|2nd|3rd\+?)$/.test(l)
                && !/people in your network|message|connect|follow|mutual/i.test(l)) || '';
            people.push({ name: lines[0], headline, degree, profile_url: url, group });
        });
    }
    return { slug, people };
}"""

_PEOPLE_PAGE_JS = r"""() => {
    const clean = t => (t || '').replace(/\s+/g, ' ').trim();
    const out = [];
    document.querySelectorAll('main a[href*="/in/"]').forEach(a => {
        const url = a.href.split('?')[0];
        const name = clean(a.innerText).split(' 2nd')[0];
        if (!name || name.length > 80 || out.some(p => p.profile_url === url)) return;
        const card = a.closest('li, .org-people-profile-card, section') || a.parentElement;
        const lines = card.innerText.split('\n').map(clean).filter(Boolean);
        if (/linkedin member|works here|mutual connection|and \d+ other/i.test(name)) return;
        const degree = (lines.join(' ').match(/\b(1st|2nd|3rd\+?)\b/) || [''])[0];
        const headline = lines.find(l => l !== name && !/degree connection|^[•·]\s*(1st|2nd|3rd)|mutual connection|^connect$|^follow$|^message$|people you may know/i.test(l)) || '';
        out.push({ name, headline, degree, profile_url: url });
    });
    return out;
}"""

DRAFT_PROMPT = """You help a job seeker reach out to people at a company on LinkedIn about a specific job.

JOB: {title} at {company}
JOB DESCRIPTION (excerpt):
{jd}

CANDIDATE (use ONLY these facts; never invent experience, numbers or mutual history):
{candidate}

PEOPLE:
{people}

For EACH person write:
- "invite": a LinkedIn connection note, at most 190 characters including spaces. Greet by first name,
  name the role, one concrete relevant fact about the candidate, a light ask. No emojis, no hashtags.
- "message": a personal message for after they accept (or now, if already connected), 350-600 characters.
  Tailor it to the person's role: recruiters -> fit for the role and availability; engineering leaders ->
  relevant technical work and interest in the team; engineers -> genuine question about the team/stack plus a referral ask only if natural.
  Polite, specific, no flattery, no emojis. Sign off with the candidate's first name.

Return ONLY valid JSON: a list of objects with keys "profile_url", "invite", "message", in the same order as PEOPLE."""


def _load() -> Dict[str, Any]:
    try:
        return json.loads(DATA_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def get_saved(job_id: str) -> Optional[dict]:
    return _load().get(job_id)


def _save(job_id: str, result: dict) -> None:
    data = _load()
    data[job_id] = result
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    DATA_FILE.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def trim_invite(text: str, limit: int = INVITE_LIMIT) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    for sep in (". ", "! ", "? "):
        i = cut.rfind(sep)
        if i > limit * 0.6:
            return cut[: i + 1].strip()
    return cut[: cut.rfind(" ")].rstrip(",;:- ") + "…" if " " in cut else cut


async def find_people(page, job: dict, log: LogFn) -> List[dict]:
    """Collect people for this job using the signed-in LinkedIn page. Read-only."""
    people: List[dict] = []

    await log("Opening the job to find the company and hiring team…", "info")
    await page.goto(f"https://www.linkedin.com/jobs/view/{job['job_id']}/", wait_until="domcontentloaded", timeout=25000)
    await asyncio.sleep(2.5)
    await page.mouse.wheel(0, 1400)
    await asyncio.sleep(1.5)
    info = await page.evaluate(_JOB_PAGE_JS, job.get("company", ""))
    for p in info.get("people", []):
        people.append(p)
    slug = info.get("slug", "")
    if people:
        await log(f"Found {len(people)} person(s) on the job page.", "success")
    if not slug:
        await log("Couldn't find the company's LinkedIn page for this job.", "warning")
        return people

    city = (job.get("city") or "").split(",")[0].strip()
    for group, keywords, fits in GROUPS:
        found: List[dict] = []
        # Same city first (people near the job are more likely to be the right contact), then anywhere.
        queries = ([f"{kw} {city}" for kw in keywords[:2]] if city else []) + keywords
        for kw in queries:
            if len(found) >= PER_GROUP:
                break
            await log(f"Looking for {group.lower()}s ({kw})…", "info")
            await page.goto(f"https://www.linkedin.com/company/{slug}/people/?keywords={quote(kw)}",
                            wait_until="domcontentloaded", timeout=25000)
            await asyncio.sleep(random.uniform(3.0, 4.5))
            await page.mouse.wheel(0, 1600)
            await asyncio.sleep(1.5)
            for p in await page.evaluate(_PEOPLE_PAGE_JS):
                if len(found) >= PER_GROUP:
                    break
                headline = p.get("headline", "")
                if not re.search(fits, headline, re.I) or NOT_RELEVANT.search(headline):
                    continue  # LinkedIn's keyword match is loose — keep only people whose headline fits
                if any(x["profile_url"] == p["profile_url"] for x in people + found):
                    continue
                found.append({**p, "group": group})
        people.extend(found)
    await log(f"Found {len(people)} people in total.", "success")
    return people


def _candidate_summary(user: dict, resume_text: str) -> str:
    bits = [f"Name: {user.get('name') or (user.get('first_name', '') + ' ' + user.get('last_name', '')).strip()}"]
    for k, label in (("years_of_experience", "Years of experience"), ("city", "City"), ("notice_period", "Notice period")):
        if user.get(k):
            bits.append(f"{label}: {user[k]}")
    bits.append("Resume:\n" + (resume_text or "")[:3000])
    return "\n".join(bits)


def _template(person: dict, job: dict, user: dict) -> dict:
    first = (person.get("name") or "there").split()[0]
    me = user.get("first_name") or (user.get("name") or "").split(" ")[0] or ""
    role, company = job.get("title", "the open role"), job.get("company", "your company")
    invite = trim_invite(f"Hi {first}, I'm interested in the {role} role at {company} and would love to connect "
                         f"and learn more about the team.")
    message = (f"Hi {first},\n\nThanks for connecting. I came across the {role} opening at {company} and it matches "
               f"what I've been working on. I'd really appreciate any advice on the team or the hiring process, "
               f"and I'm happy to share my resume if it helps.\n\nThank you,\n{me}").strip()
    return {"invite": invite, "message": message}


async def draft_messages(llm, people: List[dict], job: dict, user: dict, resume_text: str) -> List[dict]:
    """Add 'invite' and 'message' to each person (AI if available, otherwise a plain template)."""
    drafts: Dict[str, dict] = {}
    if people and llm is not None and llm.ai_available():
        listing = "\n".join(
            f"{i + 1}. {p['name']} — {p.get('headline', '')} — group: {p.get('group', '')} — "
            f"connection: {p.get('degree') or 'unknown'} — profile_url: {p['profile_url']}"
            for i, p in enumerate(people))
        prompt = DRAFT_PROMPT.format(
            title=job.get("title", ""), company=job.get("company", ""),
            jd=(job.get("description") or "")[:1800], candidate=_candidate_summary(user, resume_text), people=listing)
        try:
            raw = await llm.generate_json(prompt)
            items = raw if isinstance(raw, list) else raw.get("people", []) if isinstance(raw, dict) else []
            for i, item in enumerate(items):
                if not isinstance(item, dict):
                    continue
                url = item.get("profile_url") or (people[i]["profile_url"] if i < len(people) else "")
                drafts[url] = {"invite": trim_invite(item.get("invite", "")), "message": (item.get("message") or "").strip()}
        except Exception as e:
            logger.warning("AI drafting failed: %s", e)

    out = []
    for p in people:
        d = drafts.get(p["profile_url"]) or _template(p, job, user)
        if not d.get("invite"):
            d = {**_template(p, job, user), **{k: v for k, v in d.items() if v}}
        out.append({**p, **d, "ai": p["profile_url"] in drafts, "connected": p.get("degree") == "1st"})
    return out


async def build_outreach(page, llm, job: dict, user: dict, resume_text: str, log: LogFn) -> dict:
    people = await find_people(page, job, log)
    if people:
        await log("Writing messages…", "info")
    people = await draft_messages(llm, people, job, user, resume_text)
    result = {"job_id": job["job_id"], "title": job.get("title", ""), "company": job.get("company", ""), "people": people}
    _save(job["job_id"], result)
    return result
