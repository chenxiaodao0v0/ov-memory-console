/* 模型价格表（USD / 百万 token）
 *
 * 来源：https://models.dev/api.json —— magpie 用的同一份价目表（models.dev）。
 * 快照：2026-12-17，覆盖本机会话里出现过的模型。
 *
 * 取价规则（与 magpie 实测对齐）：
 *   1. 模型有官方 vendor provider 的优先用官方：gpt-* → openai、glm-* → zai、
 *      hy4-* → tencent-tokenhub、deepseek-v4-* → deepseek、doubao-* → volcengine
 *   2. 官方没有该模型时（deepseek-v4.1-flash-* 等），取 models.dev 各 provider
 *      的非零价格众数（平票取输入价高者）
 *   3. 少量别名：doubao-seed-2-1-pro → 260915 版；hy4-free → hy4-flash-free
 *   4. 找不到返回 null（页面显示 —，不猜价）
 *
 * 与 magpie 实测对照：
 *   · deepseek-v4.1-flash-1214：0.3 / 1.2 / 0.006 —— magpie 行成本逐条吻合
 *     （如 in=3291 out=3060 cache=440064 → $0.007299684）
 *   · hy4-flash：0.07 / 0.281 / 0.003 —— magpie 行成本逐条吻合
 *   · glm-5.3-flash：0.15 / 0.5 / 0.03 —— magpie 会话 $0.014 / $0.045 吻合
 *   · gpt-5.6-sol：5 / 30 / 0.5 —— magpie 会话 $0.048 / $0.071 吻合
 */

"use strict";

const PRICES = {
    "deepseek-v4.1-flash-1017": { in: 0.3, out: 1.2, cacheRead: 0.006, cacheWrite: 0 },
    "deepseek-v4.1-flash-1214": { in: 0.3, out: 1.2, cacheRead: 0.006, cacheWrite: 0 },
    "deepseek-v4.1-flash": { in: 0.3, out: 1.2, cacheRead: 0.006, cacheWrite: 0 },
    "deepseek-v4-flash": { in: 0.15, out: 0.6, cacheRead: 0.003, cacheWrite: 0 },
    "deepseek-flash": { in: 0.15, out: 0.6, cacheRead: 0.003, cacheWrite: 0 },
    "deepseek-v4-pro": { in: 0.66, out: 1.98, cacheRead: 0.022, cacheWrite: 0 },
    "glm-5.3-flash": { in: 0.15, out: 0.5, cacheRead: 0.03, cacheWrite: 0 },
    "gpt-5.6-sol": { in: 5, out: 30, cacheRead: 0.5, cacheWrite: 6.25 },
    "gpt-5.5": { in: 5, out: 30, cacheRead: 0.5, cacheWrite: 0 },
    "gpt-5.4": { in: 2.5, out: 15, cacheRead: 0.25, cacheWrite: 0 },
    "gpt-5.6-luna": { in: 0.2, out: 1.2, cacheRead: 0.02, cacheWrite: 0.25 },
    "gpt-6-sol": { in: 2, out: 10, cacheRead: 0.2, cacheWrite: 2.5 },
    "gpt-6.1-sol": { in: 2, out: 10, cacheRead: 0.1, cacheWrite: 2.5 },
    "hy4-flash": { in: 0.07, out: 0.281, cacheRead: 0.003, cacheWrite: 0 },
    "hy4-flash-free": { in: 0, out: 0, cacheRead: 0, cacheWrite: 0 },
    "hy4-free": { in: 0, out: 0, cacheRead: 0, cacheWrite: 0 },
    "doubao-seed-2-1-pro": { in: 0.8983, out: 4.49149, cacheRead: 0.17966, cacheWrite: 0 },
};

const ALIASES = {
    "doubao-seed-2-1-pro": "doubao-seed-2-1-pro",
    "deepseek-v4.1-flash-fast": "deepseek-v4.1-flash",
};

function priceFor(model) {
    let key = String(model || "").trim().toLowerCase();
    if (!key) return null;
    if (ALIASES[key]) key = ALIASES[key];
    if (PRICES[key]) return PRICES[key];
    const slash = key.lastIndexOf("/");
    if (slash >= 0 && PRICES[key.slice(slash + 1)]) return PRICES[key.slice(slash + 1)];
    return null;
}

/** 单会话成本（USD）。tokens: {input_tokens, output_tokens, cache_tokens, cache_write_tokens} */
function costOf(model, tokens) {
    const price = priceFor(model);
    if (!price || !tokens) return null;
    const input = Number(tokens.input_tokens || 0);
    const output = Number(tokens.output_tokens || 0);
    const cacheRead = Number(tokens.cache_tokens || 0);
    const cacheWrite = Number(tokens.cache_write_tokens || 0);
    const cost = (input * price.in + output * price.out
        + cacheRead * price.cacheRead + cacheWrite * price.cacheWrite) / 1000000;
    return Number.isFinite(cost) ? Math.round(cost * 1e10) / 1e10 : null;
}

module.exports = { PRICES, ALIASES, priceFor, costOf };
