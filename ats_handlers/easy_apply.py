"""
ats_handlers/easy_apply.py — LinkedIn Easy Apply handler.

Works with LinkedIn's 2026 form (a native <dialog data-testid="dialog">, labels linked by id,
type-ahead city box) and the older .jobs-easy-apply-modal layout.

Answer order for each empty field:
  1. Your profile (name, email, phone, city, notice period, CTC, links...)
  2. An answer you confirmed earlier (answer cache)
  3. AI suggestion -> you confirm or edit it in the dashboard (never sent unconfirmed)
Nothing is submitted here: on the last page it stops and waits for "Confirm & Submit".
"""

import asyncio
import logging
import random
import re
from typing import Awaitable, Callable, Dict, List, Optional

from ats_handlers.base import ApplyResult, ApplyStatus, BaseATSHandler

logger = logging.getLogger("apply_nav.ats.easy_apply")

DIALOG_SELECTOR = "dialog[open], dialog[data-testid='dialog'], [role='dialog'], .jobs-easy-apply-modal"
SKIP = "__SKIP__"
CANCEL = "__CANCEL__"

AskFn = Callable[[str, str, List[str], str], Awaitable[str]]

_EXTRACT_FIELDS_JS = r"""root => {
    const vis = e => !!(e && (e.offsetWidth || e.offsetHeight || e.getClientRects().length));
    const clean = t => (t || '').replace(/\s+/g, ' ').replace(/\s*\*\s*$/, '').trim();
    const byId = id => { try { return root.querySelector(`label[for="${CSS.escape(id)}"]`); } catch (e) { return null; } };
    const labelFor = el => {
        let t = '';
        if (el.id) { const l = byId(el.id); if (l) t = l.innerText; }
        if (!t && el.getAttribute('aria-labelledby'))
            t = el.getAttribute('aria-labelledby').split(/\s+/).map(i => document.getElementById(i)?.innerText || '').join(' ');
        if (!t) t = el.getAttribute('aria-label') || '';
        if (!t) { const l = el.closest('label'); if (l) t = l.innerText; }
        if (!t) { const lg = el.closest('fieldset')?.querySelector('legend'); if (lg) t = lg.innerText; }
        if (!t) t = el.getAttribute('placeholder') || '';
        return clean(t).split('\n')[0];
    };
    let n = 0;
    const mark = el => { const k = 'an' + Date.now().toString(36) + (n++); el.setAttribute('data-an', k); return k; };
    const out = [];
    root.querySelectorAll('input:not([type]), input[type=text], input[type=tel], input[type=email], input[type=number], input[type=url], textarea, select')
      .forEach(el => {
        if (!vis(el) || el.disabled || el.readOnly) return;
        const isSel = el.tagName === 'SELECT';
        const opts = isSel ? [...el.options].map(o => o.text.trim()).filter(t => t && !/^select( an)? option/i.test(t)) : [];
        let value = el.value || '';
        if (isSel) { const o = el.options[el.selectedIndex]; value = (o && el.selectedIndex >= 0 && !/^select( an)? option/i.test(o.text)) ? o.text.trim() : ''; }
        out.push({ key: mark(el), kind: isSel ? 'select' : (el.tagName === 'TEXTAREA' ? 'textarea' : 'text'),
            inputType: el.type || 'text', label: labelFor(el), value, options: opts,
            required: el.required || el.getAttribute('aria-required') === 'true',
            typeahead: el.getAttribute('data-testid') === 'typeahead-input' || el.getAttribute('role') === 'combobox'
                || el.getAttribute('aria-autocomplete') === 'list' });
      });
    const groups = {};
    root.querySelectorAll('input[type=radio]').forEach(r => {
        const g = r.name || r.closest('fieldset')?.id || 'radio';
        (groups[g] = groups[g] || []).push(r);
    });
    Object.values(groups).forEach(rs => {
        const fs = rs[0].closest('fieldset');
        const legend = clean(fs?.querySelector('legend')?.innerText || fs?.getAttribute('aria-label') || '').split('\n')[0];
        const radios = rs.map(r => ({ key: mark(r), checked: r.checked,
            text: clean(byId(r.id)?.innerText || r.closest('label')?.innerText || r.value) }));
        const checked = radios.find(r => r.checked);
        out.push({ key: radios[0].key, kind: 'radio', label: legend, value: checked ? checked.text : '',
            options: radios.map(r => r.text), radios, required: true });
    });
    root.querySelectorAll('input[type=checkbox]').forEach(c => {
        if (!vis(c) && !vis(c.closest('label')) && !vis(byId(c.id))) return;
        out.push({ key: mark(c), kind: 'checkbox', label: labelFor(c), value: c.checked ? 'checked' : '',
            options: [], required: c.required });
    });
    const files = [...root.querySelectorAll('input[type=file]')].map(f => mark(f));
    const errors = [...root.querySelectorAll('[role=alert], .artdeco-inline-feedback--error, [data-test-form-element-error-messages]')]
        .map(e => clean(e.innerText)).filter(Boolean);
    const invalid = [...root.querySelectorAll('[aria-invalid=true]')].map(labelFor).filter(Boolean);
    const progress = clean(root.querySelector('[role=progressbar], progress')?.getAttribute('aria-valuenow')
        || (root.innerText.match(/\d+\s*\/\s*\d+\s*pages?|\d+%/) || [''])[0]);
    const heading = clean(root.querySelector('h3, h2')?.innerText || '');
    return { fields: out, files, errors, invalid, progress, heading };
}"""


class EasyApplyHandler(BaseATSHandler):
    """Fills LinkedIn Easy Apply forms page by page, asking you when it isn't sure."""

    ats_type = "easy_apply"

    def __init__(self, ws_broadcaster=None, llm_adapter=None, answer_cache=None, resume_manager=None,
                 ask_user: Optional[AskFn] = None):
        super().__init__(ws_broadcaster, llm_adapter, answer_cache, resume_manager)
        self.ask_user = ask_user
        self.page = None  # the page the form ended up on (may be a new tab)

    # ─── Main flow ────────────────────────────────────────────

    async def fill_form(self, page, job_info: dict) -> ApplyResult:
        self.page = page
        button = await self._find_easy_apply_button(page)
        if not button:
            return ApplyResult(ApplyStatus.FAILED, "No Easy Apply button on this job (it may be closed or external).")

        await self._emit("Opening the Easy Apply form…", "info")
        await self._mouse_jitter(page)
        await self._random_delay(0.8, 1.6)
        context = page.context
        pages_before = len(context.pages)
        await button.click()

        dialog = await self._wait_for_form(page, context, pages_before)
        if dialog is None:
            return ApplyResult(ApplyStatus.FAILED, "The Easy Apply form didn't open. LinkedIn may have changed its layout.")
        await self._emit("Form opened.", "success")

        user = job_info.get("user_data", {}) or {}
        structured = self.resume.get_structured() if self.resume else {}
        uploaded = False
        last_signature = None
        stuck = 0

        for step in range(1, 21):
            await asyncio.sleep(1.0)
            info = await dialog.evaluate(_EXTRACT_FIELDS_JS)
            label = info.get("heading") or f"page {step}"
            await self._emit(f"Page {step}: {label}" + (f" ({info['progress']})" if info.get("progress") else ""), "info")

            if info.get("files") and not uploaded:
                uploaded = await self._maybe_upload_resume(dialog, info["files"])

            filled = 0
            for field in info.get("fields", []):
                result = await self._handle_field(dialog, field, user, structured)
                if result == CANCEL:
                    return ApplyResult(ApplyStatus.FAILED, "Cancelled by you.")
                filled += 1 if result else 0
            if filled:
                await self._emit(f"Filled {filled} field(s).", "success")

            # What can we click?
            submit = dialog.locator("button").filter(has_text=re.compile(r"^\s*submit( application)?\s*$", re.I))
            review = dialog.locator("button").filter(has_text=re.compile(r"^\s*review\b", re.I))
            nxt = dialog.locator("button").filter(has_text=re.compile(r"^\s*(next|continue)\b", re.I))

            if await self._visible(submit):
                await self._emit("Everything is filled. Review it in the browser, then click Confirm & Submit.", "warning")
                return ApplyResult(ApplyStatus.PENDING_REVIEW, "Ready for your review")

            target = review if await self._visible(review) else (nxt if await self._visible(nxt) else None)
            if target is None:
                if await self._application_sent(self.page):
                    return ApplyResult(ApplyStatus.SUCCESS, "Application sent")
                await self._emit("I can't find a Next/Review button. Please finish in the browser window.", "warning")
                return ApplyResult(ApplyStatus.HITL_REQUIRED, "Couldn't find the next button")

            signature = (info.get("heading"), info.get("progress"), len(info.get("fields", [])))
            stuck = stuck + 1 if signature == last_signature else 0
            last_signature = signature
            if stuck >= 1:
                problems = info.get("errors") or info.get("invalid") or ["something on this page"]
                answer = await self._ask(
                    "LinkedIn won't go to the next page. Please fix this in the browser window, then press Continue: "
                    + "; ".join(problems[:4]), "Continue", ["Continue"], "confirm")
                if answer == CANCEL:
                    return ApplyResult(ApplyStatus.FAILED, "Cancelled by you.")
                stuck = 0
                last_signature = None
                continue

            await self._mouse_jitter(self.page)
            await self._random_delay(0.8, 1.8)
            await target.first.click()
            await asyncio.sleep(1.5)

        return ApplyResult(ApplyStatus.HITL_REQUIRED, "The form has more pages than expected — please finish in the browser.")

    # ─── Opening the form ─────────────────────────────────────

    async def _find_easy_apply_button(self, page):
        candidates = [
            page.locator("button[aria-label*='Easy Apply']"),
            page.locator("a[href*='openSDUIApplyFlow=true']"),
            page.locator("button:has-text('Easy Apply'), a:has-text('Easy Apply')"),
        ]
        for loc in candidates:
            for i in range(4):
                try:
                    if await loc.nth(i).is_visible():
                        return loc.nth(i)
                except Exception:
                    break
        return None

    async def _wait_for_form(self, page, context, pages_before: int):
        """The form may open as a dialog on this page, or on a new page/tab."""
        for _ in range(24):  # ~12 s
            await asyncio.sleep(0.5)
            candidates = [page]
            if len(context.pages) > pages_before:
                candidates = list(reversed(context.pages))
            for p in candidates:
                loc = p.locator(DIALOG_SELECTOR)
                try:
                    for i in range(3):
                        d = loc.nth(i)
                        if await d.is_visible() and await d.locator("input, select, textarea").first.is_visible():
                            self.page = p
                            return d
                    if "/apply" in p.url and await p.locator("form").first.is_visible():
                        self.page = p
                        return p.locator("form").first
                except Exception:
                    continue
        return None

    # ─── Fields ───────────────────────────────────────────────

    async def _handle_field(self, dialog, field: dict, user: dict, structured: dict):
        """Returns True if filled, False if left alone, CANCEL if the user cancelled."""
        label = field.get("label") or ""
        if field.get("value") or not label:
            return False

        answer, source = self._profile_answer(label, field, user, structured), "profile"
        if not answer and self.cache:
            answer, source = (self.cache.get(label) or ""), "saved"
        if not answer:
            if not field.get("required") and field["kind"] != "radio":
                return False
            suggestion = ""
            if self.llm:
                try:
                    profile = {**structured, **{k: v for k, v in user.items() if v}}
                    suggestion = await self.llm.answer_question(label, field.get("options", []), profile, use_cache=False)
                except TypeError:
                    suggestion = await self.llm.answer_question(label, field.get("options", []), structured)
                except Exception as e:
                    logger.debug("AI suggestion failed: %s", e)
            answer = await self._ask(label, suggestion, field.get("options", []), field["kind"])
            if answer == CANCEL:
                return CANCEL
            if not answer or answer == SKIP:
                await self._emit(f"Left for you to fill in the browser: {label}", "warning")
                return False
            source = "you"

        ok = await self._fill(dialog, field, answer)
        if ok:
            shown = answer if len(answer) < 60 else answer[:57] + "…"
            await self._emit(f"{label} → {shown}  ({source})", "info")
        return ok

    def _profile_answer(self, label: str, field: dict, user: dict, structured: dict) -> str:
        l = label.lower()
        name = (user.get("name") or structured.get("name") or "").split()
        first = user.get("first_name") or (name[0] if name else "")
        last = user.get("last_name") or (name[-1] if len(name) > 1 else "")
        phone = re.sub(r"^\+?91[\s-]*", "", user.get("phone") or structured.get("phone") or "").strip()
        if "country code" in l or "country/region" in l:
            raw = user.get("phone") or structured.get("phone") or ""
            return "India (+91)" if re.match(r"^\s*(\+?91)", raw) else ""
        rules = [
            (("first name", "given name"), first),
            (("last name", "surname", "family name"), last),
            (("full name",), f"{first} {last}".strip()),
            (("email",), user.get("email") or structured.get("email")),
            (("mobile phone", "phone number", "mobile number", "phone"), phone),
            (("city", "location"), user.get("city")),
            (("linkedin",), user.get("linkedin_url")),
            (("github", "portfolio", "website"), user.get("github_url")),
            (("notice period",), user.get("notice_period")),
            (("current ctc", "current salary", "current compensation"), user.get("current_ctc")),
            (("expected ctc", "expected salary", "expected compensation", "salary expectation"), user.get("expected_ctc")),
        ]
        for keys, value in rules:
            if value and any(k in l for k in keys):
                # "Years of experience with Kafka" is not total experience — never auto-answer those.
                return str(value)
        if user.get("years_of_experience") and re.search(r"(total|overall|how many years of (work|professional) experience)", l):
            return str(user["years_of_experience"])
        return ""

    async def _fill(self, dialog, field: dict, answer: str) -> bool:
        kind = field["kind"]
        try:
            if kind == "radio":
                choice = self._best_option(answer, [r["text"] for r in field.get("radios", [])])
                if choice is None:
                    return False
                key = field["radios"][choice]["key"]
                el = dialog.locator(f"[data-an='{key}']")
                rid = await el.get_attribute("id")
                lab = dialog.locator(f"label[for='{rid}']") if rid else None
                if lab is not None and await lab.count():
                    await lab.first.click()
                else:
                    await el.check(force=True)
                return True
            el = dialog.locator(f"[data-an='{field['key']}']").first
            if kind == "select":
                choice = self._best_option(answer, field.get("options", []))
                if choice is None:
                    return False
                await el.select_option(label=field["options"][choice])
                return True
            if kind == "checkbox":
                if re.search(r"\b(yes|true|agree|i do|checked)\b", answer, re.I):
                    await el.check(force=True)
                    return True
                return False
            await el.click()
            await el.fill("")
            await el.type(answer, delay=random.randint(25, 60))
            if field.get("typeahead"):
                await asyncio.sleep(1.5)
                option = self.page.get_by_role("option").first
                if await option.count():
                    await option.click()
                else:
                    await el.press("ArrowDown")
                    await el.press("Enter")
            return True
        except Exception as e:
            logger.debug("Fill failed for %s: %s", field.get("label"), e)
            return False

    @staticmethod
    def _best_option(answer: str, options: List[str]) -> Optional[int]:
        a = answer.strip().lower()
        if not options:
            return None
        for i, o in enumerate(options):
            if o.strip().lower() == a:
                return i
        for i, o in enumerate(options):
            if a and (a in o.lower() or o.lower() in a):
                return i
        return None

    async def _maybe_upload_resume(self, dialog, file_keys: List[str]) -> bool:
        try:
            from resume_manager import get_resume_pdf_path
            pdf = get_resume_pdf_path()
        except Exception:
            pdf = None
        if not pdf or not pdf.exists():
            return False
        try:
            await dialog.locator(f"[data-an='{file_keys[0]}']").set_input_files(str(pdf))
            await self._emit(f"Uploaded your active resume ({pdf.name}).", "success")
            await asyncio.sleep(2)
            return True
        except Exception as e:
            logger.debug("Resume upload failed: %s", e)
            return False

    # ─── Helpers ──────────────────────────────────────────────

    async def _ask(self, question: str, suggested: str, options: List[str], kind: str) -> str:
        if not self.ask_user:
            return SKIP
        return await self.ask_user(question, suggested or "", options or [], kind)

    @staticmethod
    async def _visible(loc) -> bool:
        try:
            return await loc.first.is_visible()
        except Exception:
            return False

    @staticmethod
    async def _application_sent(page) -> bool:
        try:
            return await page.get_by_text(re.compile(r"application (was )?sent|your application was submitted", re.I)).count() > 0
        except Exception:
            return False

    async def submit(self) -> bool:
        """Click the final Submit button (only called after you confirm in the dashboard)."""
        page = self.page
        if page is None:
            return False
        btn = page.locator(DIALOG_SELECTOR).locator("button").filter(has_text=re.compile(r"^\s*submit( application)?\s*$", re.I))
        if not await self._visible(btn):
            btn = page.locator("button").filter(has_text=re.compile(r"submit application", re.I))
        if not await self._visible(btn):
            return False
        await self._mouse_jitter(page)
        await self._random_delay(1.0, 2.0)
        await btn.first.click()
        await asyncio.sleep(4)
        return True

    async def cleanup(self, page, broadcast_fn=None) -> None:
        """Nothing to do: the browser is closed after each application."""
        return None
