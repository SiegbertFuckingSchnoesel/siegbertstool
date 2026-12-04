// KFZ-Zentrale — KI-Client: Cloudflare Workers AI (OpenAI-kompatibler Endpunkt)
// Diagnosen, Kennfeld-Optimierung, Zusammenfassungen. Token aus cf_token (0600), nie im Repo.
'use strict';
const cfg = require('../config');

async function aiChat(messages, opts = {}) {
  if (!cfg.ai.token) throw new Error('CF_AI_TOKEN fehlt (kfz.env)');
  const url = `https://api.cloudflare.com/client/v4/accounts/${cfg.ai.account}/ai/v1/chat/completions`;
  const res = await fetch(url, {
    method: 'POST',
    headers: {
      'Authorization': `Bearer ${cfg.ai.token}`,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({
      model: cfg.ai.model,
      messages,
      max_tokens: opts.maxTokens || 2048,
      temperature: opts.temperature ?? 0.3,
    }),
    signal: AbortSignal.timeout(opts.timeoutMs || 120_000),
  });
  if (!res.ok) {
    const t = (await res.text()).slice(0, 300);
    throw new Error(`AI ${res.status}: ${t}`);
  }
  const data = await res.json();
  const msg = data?.choices?.[0]?.message || {};
  // GLM-5.3 ist ein Reasoning-Modell: Text kann in content oder reasoning* liegen
  const text = String(msg.content || '').trim() ||
    String(msg.reasoning_content || '').trim() ||
    String(msg.reasoning || '').trim() || '';
  return { text, raw: data };
}

// JSON-Antwort erzwingen (robust: fences entfernen, brace-balanced scannen)
function extractJson(text) {
  let t = String(text || '').trim().replace(/```(?:json)?\s*/g, '').replace(/```/g, '').trim();
  try {
    const j = JSON.parse(t);
    if (j && typeof j === 'object') return j;
  } catch (_) { /* weiter scannen */ }
  let best = null;
  for (let start = 0; start < t.length; start++) {
    if (t[start] !== '{') continue;
    let depth = 0;
    for (let k = start; k < t.length; k++) {
      const ch = t[k];
      if (ch === '{') depth++;
      else if (ch === '}') {
        depth--;
        if (depth === 0) {
          const frag = t.slice(start, k + 1);
          try {
            const j = JSON.parse(frag);
            if (j && typeof j === 'object' && !best) best = j;
          } catch (_) { /* unvollstaendiges stueck */ }
          break;
        }
      }
    }
  }
  return best;
}

async function aiJson(messages, opts = {}) {
  const { text } = await aiChat(messages, opts);
  const j = extractJson(text);
  if (!j) throw new Error('KI-Antwort enthaelt kein JSON: ' + text.slice(0, 200));
  return j;
}

module.exports = { aiChat, aiJson, extractJson };
