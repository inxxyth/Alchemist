---
name: Social Campaign (X · LinkedIn · Instagram)
description: Draft a Veylora social campaign for X, LinkedIn and Instagram, including a rendered Remotion Instagram Reel, and save everything to Buffer as drafts. Use when asked to make posts, content, a campaign, a carousel or a reel for social media, or to turn an idea or report into X/LinkedIn/Instagram content.
---

# Social Campaign — X · LinkedIn · Instagram

Produces one campaign per run: **X post + LinkedIn post + Instagram carousel or reel**,
saved to Buffer as **drafts**. Nothing publishes without the founder.

## Non-negotiables

1. **Drafts only.** Always `saveToDraft: true`. Never `shareNow`. Never schedule
   unless the user gives an explicit local time.
2. **No competitor names, ratings or product-specific numbers.** Compare
   techniques and policy, not vendors. If a claim needs a named vendor to land,
   drop the claim.
3. **Every number needs a source, stated in the copy.** Use only the vetted
   sources in `references/evidence-sources.md`. No invented statistics,
   no "X times better", no implied customer counts or revenue.
4. **No unverifiable product claims.** Veylora claims are limited to what the
   codebase actually does: sidecar connectors, policy graph with
   evidence-or-refusal, human approval + audit trail, PII scrub, curfew, UAE
   residency, `MSOE_LLM_EXTERNAL=off` fallback.
5. **No PII, no secrets.** Screenshots must come from the synthetic demo
   (`demo-api-key-2026`, `SYNTHETIC DEMO` banner). Never capture real student data.

## Workflow

Copy and track:

```
- [ ] 1. Brief: platform goals, angle, one-line thesis
- [ ] 2. Evidence: pick 3–5 claims from references/evidence-sources.md
- [ ] 3. Copy: X (≤ 250 chars), LinkedIn (900–1,900 chars), IG caption (≤ 2,200)
- [ ] 4. Visuals: carousel slides and/or Remotion reel
- [ ] 5. Buffer: upload media, create drafts, screenshot-check the draft list
- [ ] 6. Report: texts, draft IDs, what the founder must do
```

### 1. Brief

State the thesis in one sentence. Default Veylora thesis:
*"Schools don't need another dashboard — they need the work done, inside the
systems they already use, with evidence and a human approving every write."*

### 2. Evidence

Read `references/evidence-sources.md`. Choose 3–5 claims. Each must be
official policy, a public survey, or a published benchmark — with the
attribution written into the post ("OECD TALIS 2024", "MoE 2025–26 policy").

### 3. Copy

- **X**: lead with the thesis, 2–3 short lines, ≤ 250 characters, one idea.
- **LinkedIn**: thesis line, the problem, 3–4 evidence bullets, what Veylora
  does (sidecar framing), closing line with `Read · explain · propose · approve.`
- **Instagram**: hook line, "swipe"/"watch" cue, one benefit per line, 5–7
  hashtags. Emoji sparse (max 2).

### 4. Visuals

**Carousel** (1080×1350): Stillwater palette `#F4F2EC` paper, `#17282E` ink,
`#146B7E` teal, `#5C6C70` muted. Serif headlines, sans body, footer
`Veylora · BY ALCHEMIST`, page counter. 5–7 slides:
cover → problem → policy/tension → trust/evidence → Veylora → close.
Use Noto Serif/Sans via PIL; avoid `→` and `★` glyphs (they tofu in Noto Sans).

**Reel** (1080×1920, Remotion): canonical project at
`/home/inxxyth/Desktop/Alchemist/social/reel` (override with `$VEYLORA_REEL_DIR`).
This skill exists in two copies — project (`.opencode/skills/`) and global
(`~/.config/opencode/skills/`) — with identical content; the render script
resolves the reel project from any copy, from any working directory.

```bash
# 1. edit scenes (copy props.example.json to props.json first if missing)
$EDITOR /home/inxxyth/Desktop/Alchemist/social/reel/props.json
# 2. render (adds ~4 min; needs ffmpeg) — skill may be the global or project copy
bash ~/.config/opencode/skills/social-campaign/scripts/render-reel.sh
# 3. poster frame for the LinkedIn/X cover (optional)
ffmpeg -y -ss 1 -i /home/inxxyth/Desktop/Alchemist/social/reel/out/veylora-reel.mp4 -frames:v 1 /home/inxxyth/Desktop/Alchemist/social/reel/out/poster.png
```

Scenes are data, not code: each has `eyebrow`, `title[]` (1–2 lines), `body[]`
(2–3 lines ≤ 46 chars). 6 scenes × 90 frames = 18s at 30fps.

### 5. Buffer

Follow `references/buffer-workflow.md`: `get_account` → `list_channels`,
`upload_asset` (presign + `curl -T`), then `create_post` with
`saveToDraft: true`. Instagram video posts need `metadata.instagram.type: "reel"`.
Verify with `list_posts({ status: ["draft"] })` before reporting.

### 6. Report

Give the exact texts, draft IDs, media counts, and the one manual step:
review the drafts in Buffer and schedule them.

## Failure modes to avoid

| Symptom | Cause | Fix |
|---|---|---|
| `401` on media PUT | presigned token mistyped/truncated | re-run `upload_asset`, use the fresh URL verbatim |
| `[]` from channels | wrong org / no channels connected | re-run `get_account`, confirm the org ID |
| Empty Instagram preview | video type not set | `metadata.instagram.type: "reel"` (or `post` for images) |
| Tofu boxes on slides | missing glyph in Noto Sans | use ASCII (`·`, `/`, `-`) instead of `→ ★ —` in stat lines |
| Renderer hang | first run downloads headless shell | `npx remotion browser ensure` once |
