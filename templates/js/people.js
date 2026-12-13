/* ─────────────────────────────────────────────────────────
   Apply-Nav — people.js
   "Find people" for a job: hiring team, recruiters, engineering leaders,
   senior engineers — with a connection note (≤200 chars) and a message each.
   Nothing is sent from here: you copy the text and send it on LinkedIn.
   ───────────────────────────────────────────────────────── */

let _peopleJobId = null;
let _peopleBusy = false;
const INVITE_LIMIT = 200;

function initPeople() {
    onWsMessage(msg => {
        if (msg.event === 'outreach_ready' && msg.data?.job_id === _peopleJobId) {
            _peopleBusy = false;
            renderPeople(msg.data);
        } else if (msg.event === 'outreach_failed' && msg.data?.job_id === _peopleJobId) {
            _peopleBusy = false;
            document.getElementById('people-body').innerHTML =
                `<p class="coach-error">${esc(msg.data.message || 'Something went wrong.')}</p>`;
            document.getElementById('people-refresh-btn').disabled = false;
        } else if (_peopleBusy && msg.type === 'log' && msg.message) {
            const steps = document.getElementById('people-progress');
            if (steps) steps.insertAdjacentHTML('beforeend', `<li>${esc(msg.message)}</li>`);
        }
    });
}

function openPeopleModal(subtitle) {
    document.getElementById('people-subtitle').textContent = subtitle || '';
    document.getElementById('people-modal').classList.add('visible');
}

function closePeople() {
    document.getElementById('people-modal').classList.remove('visible');
}

async function findPeople(jobId, refresh = false) {
    if (!jobId) return;
    _peopleJobId = jobId;
    const job = (typeof activeJobs !== 'undefined' && activeJobs.find(j => j.job_id === jobId))
        || (typeof coach !== 'undefined' && coach.jobs[jobId]) || {};
    openPeopleModal([job.title, job.company].filter(Boolean).join(' · '));
    const body = document.getElementById('people-body');
    const refreshBtn = document.getElementById('people-refresh-btn');

    if (!refresh) {
        const saved = await fetch(`/api/outreach/${encodeURIComponent(jobId)}`).then(r => r.ok ? r.json() : null).catch(() => null);
        if (saved) { renderPeople(saved); return; }
    }

    body.innerHTML = `
        <p class="hint">Looking through LinkedIn for the hiring team, recruiters, engineering leaders and senior engineers.
            This takes about 30–60 seconds.</p>
        <ul class="people-progress" id="people-progress"></ul>`;
    refreshBtn.disabled = true;
    _peopleBusy = true;
    try {
        const res = await fetch(`/api/outreach/${encodeURIComponent(jobId)}`, { method: 'POST' });
        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            throw new Error(err.detail || 'Could not start.');
        }
    } catch (e) {
        _peopleBusy = false;
        refreshBtn.disabled = false;
        body.innerHTML = `<p class="coach-error">${esc(e.message)}</p>`;
    }
}

function renderPeople(result) {
    const body = document.getElementById('people-body');
    document.getElementById('people-refresh-btn').disabled = false;
    document.getElementById('people-subtitle').textContent = [result.title, result.company].filter(Boolean).join(' · ');
    const people = result.people || [];
    if (!people.length) {
        body.innerHTML = `<p class="hint">No one found for ${esc(result.company || 'this company')}. The company page may be
            hidden, or LinkedIn showed no matching people. Try "Search again" later.</p>`;
        return;
    }
    const order = ['Hiring team', 'In your network', 'Recruiter / HR', 'Engineering leader', 'Senior engineer'];
    const groups = {};
    people.forEach((p, i) => (groups[p.group || 'Other'] = groups[p.group || 'Other'] || []).push({ ...p, idx: i }));
    const names = Object.keys(groups).sort((a, b) => (order.indexOf(a) + 99) % 99 - (order.indexOf(b) + 99) % 99);

    const anyAI = people.some(p => p.ai);
    body.innerHTML = (anyAI ? '' : '<p class="coach-warn">These are simple templates. Add a Gemini key in Settings for messages written around your resume and each person.</p>')
        + names.map(g => `
        <section class="people-group">
            <h4 class="coach-sub">${esc(g)}</h4>
            ${groups[g].map(personCard).join('')}
        </section>`).join('');
    body.querySelectorAll('textarea[data-invite]').forEach(updateCount);
}

function personCard(p) {
    const degree = p.degree ? `<span class="pill">${esc(p.degree)}</span>` : '';
    const invite = p.connected ? '' : `
        <label class="people-label">Connection note
            <span class="count" id="count-${p.idx}"></span></label>
        <textarea class="form-control people-text" rows="3" data-invite="${p.idx}" oninput="updateCount(this)">${esc(p.invite)}</textarea>
        <div class="people-actions"><button class="btn btn-secondary" onclick="copyText(this, 'invite', ${p.idx})">Copy note</button></div>`;
    return `
        <div class="person">
            <div class="person-head">
                <div>
                    <a class="person-name" href="${esc(p.profile_url)}" target="_blank" rel="noopener">${esc(p.name)}</a> ${degree}
                    <div class="hint">${esc(p.headline || '')}</div>
                </div>
                <a class="btn btn-secondary" href="${esc(p.profile_url)}" target="_blank" rel="noopener">Open profile</a>
            </div>
            ${invite}
            <label class="people-label">${p.connected ? 'Message (you are already connected)' : 'Message after they accept'}</label>
            <textarea class="form-control people-text" rows="6" data-message="${p.idx}">${esc(p.message)}</textarea>
            <div class="people-actions"><button class="btn btn-secondary" onclick="copyText(this, 'message', ${p.idx})">Copy message</button></div>
        </div>`;
}

function updateCount(el) {
    const n = el.value.length;
    const c = document.getElementById(`count-${el.dataset.invite}`);
    if (c) {
        c.textContent = `${n}/${INVITE_LIMIT}`;
        c.classList.toggle('over', n > INVITE_LIMIT);
    }
}

async function copyText(btn, kind, idx) {
    const el = document.querySelector(`textarea[data-${kind}="${idx}"]`);
    if (!el) return;
    if (kind === 'invite' && el.value.length > INVITE_LIMIT) {
        alert(`LinkedIn only allows ${INVITE_LIMIT} characters in a connection note. Shorten it first.`);
        return;
    }
    try {
        await navigator.clipboard.writeText(el.value);
    } catch (e) {
        el.select();
        document.execCommand('copy');
    }
    const old = btn.textContent;
    btn.textContent = 'Copied';
    setTimeout(() => { btn.textContent = old; }, 1500);
}
