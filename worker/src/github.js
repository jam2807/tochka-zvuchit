// GitHub Actions workflow_dispatch helper. A fine-grained PAT stored in Worker secret
// GITHUB_TOKEN needs Actions: read and write on the repository. If it is missing or
// the call fails, the broadcast still works from D1 and fallback music.

const WORKFLOW_RE = /^[A-Za-z0-9_.-]+\.ya?ml$/;
const REPO_RE = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/;

export async function dispatchWorkflow(env, workflow, inputs = {}, fetchImpl = fetch) {
  if (!WORKFLOW_RE.test(workflow)) {
    return { ok: false, skipped: true, reason: 'bad_workflow_name', message: 'Некорректное имя workflow' };
  }
  const token = env.GITHUB_TOKEN;
  const repo = (env.GITHUB_REPO || '').trim();
  if (!token || !repo) {
    return {
      ok: false,
      skipped: true,
      reason: 'not_configured',
      message: 'Не заданы секрет GITHUB_TOKEN и переменная GITHUB_REPO — ручной запуск новостей не сработает',
    };
  }
  if (!REPO_RE.test(repo)) {
    return { ok: false, skipped: true, reason: 'bad_repo', message: 'Некорректный GITHUB_REPO (нужен формат owner/repo)' };
  }
  const cleanInputs = {};
  for (const [k, v] of Object.entries(inputs || {})) {
    if (!/^[A-Za-z0-9_]+$/.test(k)) continue;
    // Текст голосовой пробы передаётся JSON-строкой (до ~600 знаков), поэтому лимит выше.
    cleanInputs[k] = String(v ?? '').slice(0, 4000);
  }
  const url = `https://api.github.com/repos/${repo}/actions/workflows/${encodeURIComponent(workflow)}/dispatches`;
  try {
    const res = await fetchImpl(url, {
      method: 'POST',
      headers: {
        Authorization: `Bearer ${token}`,
        Accept: 'application/vnd.github+json',
        'X-GitHub-Api-Version': '2022-11-28',
        'User-Agent': 'tochka-zvuchit-worker',
        'Content-Type': 'application/json',
      },
      body: JSON.stringify({ ref: env.GITHUB_REF || 'main', inputs: cleanInputs }),
      signal: AbortSignal.timeout(10000),
    });
    if (res.status === 204) {
      return { ok: true, skipped: false, status: 204, workflow };
    }
    let message = '';
    try {
      const data = await res.json();
      message = String(data?.message || '').slice(0, 240);
    } catch {
      message = (await res.text().catch(() => '')).slice(0, 240);
    }
    return { ok: false, skipped: false, status: res.status, workflow, message: message || `GitHub ответил ${res.status}` };
  } catch (err) {
    return { ok: false, skipped: false, workflow, message: `Сеть недоступна: ${String(err?.message || err).slice(0, 160)}` };
  }
}
