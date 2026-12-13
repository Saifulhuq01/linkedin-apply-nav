/* ─────────────────────────────────────────────────────────
   Apply-Nav — coach.js
   Guided flow: role → resume → suggestions → better version → job picks → apply
   ───────────────────────────────────────────────────────── */

const coach = {
    state: null,
    review: null,
    jobs: {},          // job_id -> job (with .analysis once scored)
    searching: false,
    applied: new Set(),
};

function esc(s) {
    return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function initCoach() {
    coachRefresh();
    onWsMessage(msg => {
        if (!coach.searching) return;
        if (msg.type === 'search_results') {
            (msg.jobs || []).forEach(j => { coach.jobs[j.job_id] = { ...(coach.jobs[j.job_id] || {}), ...j }; });
            coachRenderJobs();
        } else if (msg.type === 'score_result') {
            if (coach.jobs[msg.job_id]) coach.jobs[msg.job_id].analysis = msg.analysis;
            coachRenderJobs();
        } else if (msg.type === 'status' && msg.status === 'idle') {
            coach.searching = false;
            coachSetBtn('coach-find-btn', false, 'Search again');
            document.getElementById('coach-stop-btn').hidden = true;
            coachRenderJobs(true);
        }
    });
    onWsMessage(msg => {
        if (msg.event === 'apply_complete' && msg.data?.job_id) {
            coach.applied.add(msg.data.job_id);
            coachRenderJobs(!coach.searching);
        }
    });
}

async function coachRefresh() {
    try {
        const res = await fetch('/api/coach/state');
        if (!res.ok) return;
        coach.state = await res.json();
        const s = coach.state;
        const roleEl = document.getElementById('coach-role');
        const locEl = document.getElementById('coach-location');
        if (roleEl && !roleEl.value) roleEl.value = s.role || '';
        if (locEl && !locEl.value) locEl.value = s.location || '';
        coachRenderResume();
        coachUpdateProgress();
    } catch (e) {
        console.error('Coach state error:', e);
    }
}

function coachUpdateProgress() {
    const s = coach.state || {};
    const improved = s.resume && s.resume.source === 'coach';
    const done = {
        1: !!s.role,
        2: !!s.resume,
        3: !!coach.review,
        4: improved,
        5: Object.keys(coach.jobs).length > 0,
        6: coach.applied.size > 0,
    };
    let current = 1;
    while (current <= 6 && done[current]) current++;
    document.querySelectorAll('#coach-progress li').forEach(li => {
        const n = +li.dataset.step;
        li.className = done[n] ? 'done' : (n === current ? 'current' : '');
    });
    // Steps unlock in order, but anything already reached stays usable.
    for (let n = 2; n <= 6; n++) {
        const el = document.getElementById(`coach-step-${n}`);
        let unlocked = done[n - 1] || done[n];
        if (n === 4) unlocked = !!coach.review || improved || !!document.getElementById('coach-improved')?.value;
        if (n === 5) unlocked = !!s.role && !!s.resume;
        if (n === 6) unlocked = Object.keys(coach.jobs).length > 0;
        el?.classList.toggle('locked', !unlocked);
    }
}

function coachSetBtn(id, busy, text) {
    const b = document.getElementById(id);
    if (!b) return;
    b.disabled = busy;
    if (text) b.innerText = text;
}

async function coachPost(url, body) {
    const res = await fetch(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: body ? JSON.stringify(body) : undefined,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `Request failed (${res.status})`);
    return data;
}

// ── Step 1 ────────────────────────────────────────────────
async function coachSaveRole() {
    const role = document.getElementById('coach-role').value.trim();
    const location = document.getElementById('coach-location').value.trim();
    if (!role) { alert('Type the role you want, e.g. "Java Backend Developer".'); return; }
    try {
        await coachPost('/api/coach/role', { role, location });
        coach.review = null;
        await coachRefresh();
        document.getElementById('coach-step-2').scrollIntoView({ behavior: 'smooth', block: 'start' });
    } catch (e) { alert(e.message); }
}

// ── Step 2 ────────────────────────────────────────────────
function coachRenderResume() {
    const box = document.getElementById('coach-resume-box');
    const s = coach.state || {};
    if (!box) return;
    if (!s.resume) {
        box.innerHTML = `<p class="coach-hint">No resume yet. Upload your current resume as a PDF.</p>`;
        return;
    }
    const tag = s.resume.source === 'coach' ? '<span class="ats-badge easy-apply">Improved version</span>' : '';
    box.innerHTML = `
        <div class="coach-resume-card">
            <div><strong>${esc(s.resume.original_name)}</strong> ${tag}
                <div class="coach-hint">Active resume · used for scoring and applying</div></div>
            <a class="btn btn-secondary" href="/api/resume/file/${encodeURIComponent(s.resume.filename)}" target="_blank">Open PDF</a>
        </div>
        <details class="coach-details"><summary>Show the text I read from it</summary>
            <pre class="coach-pre">${esc(s.resume_text || '(No text found — is this a scanned image PDF?)')}</pre>
        </details>`;
}

async function coachUploadResume(input) {
    const file = input.files?.[0];
    if (!file) return;
    const form = new FormData();
    form.append('file', file);
    try {
        const res = await fetch('/api/resume/upload', { method: 'POST', body: form });
        const data = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(data.detail || 'Upload failed');
        coach.review = null;
        await coachRefresh();
        if (typeof refreshSetupStatus === 'function') refreshSetupStatus();
    } catch (e) { alert(e.message); }
    input.value = '';
}

// ── Step 3 ────────────────────────────────────────────────
async function coachReview() {
    coachSetBtn('coach-review-btn', true, 'Reviewing…');
    document.getElementById('coach-review').innerHTML = '<p class="coach-hint">Reading your resume against the role…</p>';
    try {
        coach.review = await coachPost('/api/coach/review');
        coachRenderReview();
        coachUpdateProgress();
        document.getElementById('coach-step-3').scrollIntoView({ behavior: 'smooth', block: 'start' });
    } catch (e) {
        document.getElementById('coach-review').innerHTML = `<p class="coach-error">${esc(e.message)}</p>`;
    } finally {
        coachSetBtn('coach-review-btn', false, 'Review again');
    }
}

function coachRenderReview() {
    const r = coach.review;
    const box = document.getElementById('coach-review');
    if (!r || !box) return;
    const cls = r.match_score >= 75 ? 'score-high' : r.match_score >= 50 ? 'score-mid' : 'score-low';
    const list = (items, kind) => items.length ? items.map(t => `<span class="skill-tag ${kind}">${esc(t)}</span>`).join('') : '<span class="coach-hint">—</span>';
    const sugg = r.suggestions.map((s, i) => `
        <label class="coach-sugg">
            <input type="checkbox" checked data-sugg="${i}">
            <div><div class="coach-sugg-head">${esc(s.section)}${s.problem ? ' — ' + esc(s.problem) : ''}</div>
                 <div>${esc(s.fix)}</div></div>
        </label>`).join('');
    box.innerHTML = `
        <div class="coach-score-row">
            <div class="score-badge ${cls}" style="width:56px;height:56px;font-size:1.2rem;">${r.match_score}</div>
            <div><strong>Fit for "${esc(coach.state?.role)}" today</strong><div class="coach-hint">${esc(r.summary)}</div></div>
        </div>
        ${r.ai ? '' : '<p class="coach-warn">No AI set up — these are basic checks. Add a Gemini key in Settings for a real review and a rewritten resume.</p>'}
        <h4 class="coach-sub">Strengths</h4><div class="skills-grid">${list(r.strengths, 'match')}</div>
        <h4 class="coach-sub">Gaps</h4><div class="skills-grid">${list(r.gaps, 'gap')}</div>
        <h4 class="coach-sub">Keywords recruiters search for (add only if true)</h4><div class="skills-grid">${list(r.missing_keywords, 'gap')}</div>
        <h4 class="coach-sub">Suggestions — untick any you don't want</h4>
        <div class="coach-sugg-list">${sugg || '<span class="coach-hint">No suggestions.</span>'}</div>`;
}

// ── Step 4 ────────────────────────────────────────────────
async function coachImprove() {
    const r = coach.review;
    const picked = r ? [...document.querySelectorAll('[data-sugg]')].filter(c => c.checked)
        .map(c => { const s = r.suggestions[+c.dataset.sugg]; return `${s.section}: ${s.fix}`; }) : [];
    const notes = document.getElementById('coach-notes').value;
    const editor = document.getElementById('coach-improved');
    coachSetBtn('coach-improve-btn', true, 'Writing the better version…');
    try {
        const data = await coachPost('/api/coach/improve', { suggestions: picked, notes });
        editor.value = data.text;
    } catch (e) {
        alert(`${e.message}\n\nI've put your current resume text in step 4 so you can edit it yourself.`);
        if (!editor.value) editor.value = coach.state?.resume_text || '';
    } finally {
        coachSetBtn('coach-improve-btn', false, 'Make it again');
        coachUpdateProgress();
        document.getElementById('coach-step-4').scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
}

async function coachSaveVersion() {
    const text = document.getElementById('coach-improved').value;
    const status = document.getElementById('coach-save-status');
    coachSetBtn('coach-save-btn', true, 'Creating PDF…');
    status.textContent = '';
    try {
        const data = await coachPost('/api/coach/save-version', { text });
        status.innerHTML = `Saved and now active. <a href="/api/resume/file/${encodeURIComponent(data.resume.filename)}" target="_blank">Open the PDF</a>`;
        await coachRefresh();
        if (typeof refreshSetupStatus === 'function') refreshSetupStatus();
        if (typeof loadResumeList === 'function') loadResumeList();
    } catch (e) {
        alert(e.message);
    } finally {
        coachSetBtn('coach-save-btn', false, 'Save as my resume (PDF)');
    }
}

// ── Step 5 ────────────────────────────────────────────────
async function coachFindJobs() {
    const s = coach.state || {};
    if (!s.session_valid) {
        const health = await fetch('/api/session/health').then(r => r.json()).catch(() => ({}));
        if (!health.session_valid) {
            if (confirm('You need to sign in to LinkedIn first. Open the sign-in window now?')) connectLinkedIn();
            return;
        }
    }
    coach.jobs = {};
    coach.searching = true;
    coachSetBtn('coach-find-btn', true, 'Searching LinkedIn…');
    document.getElementById('coach-stop-btn').hidden = false;
    document.getElementById('coach-jobs').innerHTML = '<p class="coach-hint">Opening LinkedIn and reading job posts. Each job is scored against your resume as it arrives…</p>';
    try {
        await coachPost('/api/search', {
            keywords: s.role,
            location: s.location || '',
            max_pages: 1,
            easy_apply: document.getElementById('coach-easy-only').checked,
            date_posted: document.getElementById('coach-date').value,
        });
    } catch (e) {
        coach.searching = false;
        coachSetBtn('coach-find-btn', false, 'Find matching jobs');
        document.getElementById('coach-stop-btn').hidden = true;
        document.getElementById('coach-jobs').innerHTML = `<p class="coach-error">${esc(e.message)}</p>`;
    }
}

function coachRenderJobs(finished = false) {
    const box = document.getElementById('coach-jobs');
    if (!box) return;
    const all = Object.values(coach.jobs);
    const scored = all.filter(j => j.analysis).sort((a, b) => b.analysis.score - a.analysis.score);
    const pending = all.length - scored.length;
    const top = scored.slice(0, 8);

    const cards = top.map((j, i) => {
        const a = j.analysis;
        const cls = a.score >= 75 ? 'score-high' : a.score >= 50 ? 'score-mid' : 'score-low';
        const done = j.already_applied || coach.applied.has(j.job_id);
        const pick = i < 3 && a.score >= 60 ? '<span class="ats-badge easy-apply">Top pick</span>' : '';
        const easy = (j.ats_type || 'easy_apply') === 'easy_apply';
        const where = `<span class="pill">${esc(siteLabel(j.ats_type))}</span>`;
        const applyLabel = done ? 'Applied' : (easy ? 'Apply' : 'Apply on site');
        const why = (a.matched_skills || []).slice(0, 6).map(t => `<span class="skill-tag match">${esc(t)}</span>`).join('');
        const gaps = (a.skill_gaps || []).slice(0, 4).map(t => `<span class="skill-tag gap">${esc(t)}</span>`).join('');
        return `
            <div class="coach-job">
                <div class="score-badge ${cls}">${a.score}</div>
                <div class="coach-job-body">
                    <div class="coach-job-title">${esc(j.title)} ${pick} ${where}</div>
                    <div class="coach-hint">${esc(j.company)} · ${esc(j.location)} ·
                        <a href="https://www.linkedin.com/jobs/view/${esc(j.job_id)}/" target="_blank">View on LinkedIn</a></div>
                    ${a.rationale ? `<div class="coach-why">${esc(a.rationale)}</div>` : ''}
                    <div class="skills-grid">${why}${gaps}</div>
                </div>
                <div class="coach-job-btns">
                    <button class="btn btn-success" ${done ? 'disabled' : ''} onclick="coachApply('${esc(j.job_id)}')">${applyLabel}</button>
                    <button class="btn btn-secondary" onclick="findPeople('${esc(j.job_id)}')">People</button>
                </div>
            </div>`;
    }).join('');

    const status = coach.searching
        ? `<p class="coach-hint">Found ${all.length} jobs · scored ${scored.length}${pending ? ` · ${pending} still being scored` : ''}…</p>`
        : (finished && !all.length ? '<p class="coach-hint">No jobs found. Try a broader role name, another location, or "Any time".</p>' : '');
    box.innerHTML = status + (cards || '');
    coachUpdateProgress();
}

function coachApply(jobId) {
    if (coach.searching) {
        alert('A search is still running. Wait for it to finish (or click Stop search), then apply.');
        return;
    }
    const j = coach.jobs[jobId] || {};
    if ((j.ats_type || 'easy_apply') !== 'easy_apply' && j.apply_url) {
        // Company-site jobs (Workday, Greenhouse…) — the app opens and pre-fills what it can.
        if (!confirm(`This job is on the company's own site (${siteLabel(j.ats_type)}). The app opens it and pre-fills what it can; you finish and submit there. Continue?`)) return;
    }
    startEasyApply(jobId);
}

function siteLabel(ats) {
    const names = { easy_apply: 'Easy Apply', workday: 'Workday', greenhouse: 'Greenhouse', lever: 'Lever',
                    icims: 'iCIMS', taleo: 'Taleo', smartrecruiters: 'SmartRecruiters', ashby: 'Ashby' };
    return names[ats || 'easy_apply'] || 'Company site';
}
