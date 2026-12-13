/* ─────────────────────────────────────────────────────────
   Apply-Nav — setup.js
   First-run checklist + "Connect LinkedIn" sign-in button.
   ───────────────────────────────────────────────────────── */

function initSetup() {
    refreshSetupStatus();
    onWsMessage(msg => {
        if (msg.event === 'login_finished') {
            setConnectBtn(false);
            refreshSetupStatus();
            if (typeof pollSessionHealth === 'function') pollSessionHealth();
            if (!msg.data?.success) {
                alert('LinkedIn sign-in did not finish. Click "Connect LinkedIn" to try again.');
            }
        }
        if (msg.type === 'status' && msg.status === 'logging_in') setConnectBtn(true);
    });
}

function setConnectBtn(busy) {
    const btn = document.getElementById('connect-linkedin-btn');
    if (!btn) return;
    btn.disabled = busy;
    btn.innerText = busy ? 'Waiting for sign-in…' : 'Connect LinkedIn';
}

async function connectLinkedIn() {
    setConnectBtn(true);
    openConsole();
    addLog('[SYSTEM] Opening a browser window for LinkedIn sign-in…', 'system');
    try {
        const res = await fetch('/api/session/login', { method: 'POST' });
        if (!res.ok) {
            const err = await res.json().catch(() => ({}));
            addLog(`[ERROR] ${err.detail || 'Could not start sign-in'}`, 'error');
            setConnectBtn(false);
        }
    } catch (e) {
        addLog(`[ERROR] ${e.message}`, 'error');
        setConnectBtn(false);
    }
}

function goToSettings() {
    switchPage('page-settings', document.getElementById('tab-settings'));
}

function goToResume() {
    switchPage('page-search', document.getElementById('tab-search'));
    const resumeTabBtn = document.querySelector('[onclick*="tab-resume"]');
    if (resumeTabBtn) switchSidebarTab('tab-resume', resumeTabBtn);
}

async function refreshSetupStatus() {
    const banner = document.getElementById('setup-banner');
    const list = document.getElementById('setup-steps');
    if (!banner || !list) return;
    try {
        const res = await fetch('/api/setup-status');
        if (!res.ok) return;
        const s = await res.json();
        const steps = [
            { done: s.linkedin, label: 'Sign in to LinkedIn', action: 'connectLinkedIn()', cta: 'Connect' },
            { done: s.profile, label: 'Fill in your name and email', action: 'goToSettings()', cta: 'Open Settings' },
            { done: s.resume, label: 'Upload your resume (PDF)', action: 'goToResume()', cta: 'Upload' },
            { done: s.ai, label: 'Optional: add an AI key for smart matching', action: 'goToSettings()', cta: 'Add key', optional: true },
        ];
        list.innerHTML = steps.map(st => `
            <li class="${st.done ? 'done' : ''}">
                <span class="step-mark">${st.done ? '✓' : (st.optional ? '○' : '•')}</span>
                <span class="step-label">${st.label}</span>
                ${st.done ? '' : `<button class="btn btn-secondary step-btn" onclick="${st.action}">${st.cta}</button>`}
            </li>`).join('');
        const requiredDone = steps.filter(st => !st.optional).every(st => st.done);
        banner.style.display = requiredDone ? 'none' : 'block';
    } catch (e) {
        console.error('Setup status error:', e);
    }
}

async function stopSearch() {
    try { await fetch('/api/search/stop', { method: 'POST' }); } catch (e) {}
}
