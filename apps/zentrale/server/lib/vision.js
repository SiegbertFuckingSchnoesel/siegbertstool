// KFZ-Zentrale — Vision-Client: Workers AI Vision (llama-4-scout) ueber ai/v1
// Fuer Foto-Import: TUV-Protokolle, Fahrzeugschein (ZB1), Fahrzeugbrief (ZB2), Fotos
'use strict';
const cfg = require('../config');
const { extractJson } = require('./ai'); // brace-balanced JSON-Extraktion wiederverwenden

const VISION_MODEL = '@cf/meta/llama-4-scout-17b-16e-instruct';
const MAX_B64 = 10 * 1024 * 1024; // ~10 MB roh

async function visionExtract(imageB64, prompt, opts = {}) {
  if (!cfg.ai.token) throw new Error('CF_AI_TOKEN fehlt (kfz.env)');
  if (!imageB64 || imageB64.length < 100) throw new Error('Bild fehlt');
  if (imageB64.length > MAX_B64) throw new Error('Bild zu gross (max ~10 MB, vorher herunterskalieren)');
  const b64 = imageB64.replace(/^data:[^,]+,/, '');
  const url = `https://api.cloudflare.com/client/v4/accounts/${cfg.ai.account}/ai/v1/chat/completions`;
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'Authorization': `Bearer ${cfg.ai.token}`, 'Content-Type': 'application/json' },
    body: JSON.stringify({
      model: opts.model || VISION_MODEL,
      messages: [{
        role: 'user',
        content: [
          { type: 'image_url', image_url: { url: 'data:image/png;base64,' + b64 } },
          { type: 'text', text: prompt },
        ],
      }],
      max_tokens: opts.maxTokens || 1800,
    }),
    signal: AbortSignal.timeout(opts.timeoutMs || 120_000),
  });
  if (!res.ok) throw new Error('Vision ' + res.status + ': ' + (await res.text()).slice(0, 200));
  const data = await res.json();
  const msg = (data.choices || [])[0]?.message || {};
  const text = String(msg.content || '').trim() || String(msg.reasoning_content || '').trim();
  return { text, json: extractJson(text) };
}

module.exports = { visionExtract, VISION_MODEL };
