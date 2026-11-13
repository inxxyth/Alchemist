// Overview tab — "what has Alan done, what needs me, what did it save?".
//
// Day 1 has no overview API, so every tile shows an em dash and every chart its
// empty state. No number is invented: a placeholder is `—`, never a plausible
// count. The guardrail sentence is repeated in each card because the overview
// is the first surface a principal sees.

import { Link } from "react-router-dom";
import {
  ALAN_GREETING,
  ALAN_GREETING_DETAIL,
  ALAN_GUARDRAIL,
  ALAN_NOTHING_STAGED,
  ALAN_NOTHING_STAGED_DETAIL,
  ALAN_TILES,
  ALAN_TILE_VALUE,
} from "../../lib/plugin";
import { EmptyState, StatTile } from "../Ui";
import { BarChart, Donut, Sparkline } from "./Infographic";

export function Overview() {
  return (
    <section className="alan-overview" data-testid="alan-overview" aria-label="Alan overview">
      <EmptyState title={ALAN_GREETING} detail={ALAN_GREETING_DETAIL} />

      <div className="stat-grid">
        {ALAN_TILES.map((tile) => (
          <StatTile
            key={tile.label}
            label={tile.label}
            value={ALAN_TILE_VALUE}
            detail={tile.detail}
          />
        ))}
      </div>

      <div className="grid-2">
        <article className="card alan-card">
          <h2>Work done (7-day)</h2>
          <Sparkline values={[]} label="Work done over the last seven days" />
          <p className="muted">{ALAN_GUARDRAIL}</p>
        </article>

        <article className="card alan-card">
          <h2>Automations by workflow</h2>
          <BarChart values={[]} label="Automations by workflow" />
          <p className="muted">{ALAN_GUARDRAIL}</p>
        </article>

        <article className="card alan-card">
          <h2>Approval outcomes</h2>
          <Donut values={[]} label="Approval outcomes" />
          <p className="muted">{ALAN_GUARDRAIL}</p>
        </article>

        <article className="card alan-card alan-brief">
          <h2>Morning Brief · 06:30 GST</h2>
          <p className="muted">No brief yet. The proactive worker starts on Day 5.</p>
          <p className="muted">{ALAN_GUARDRAIL}</p>
        </article>
      </div>

      <article className="card alan-card alan-approvals">
        <h2>Needs you</h2>
        <p>
          <strong>{ALAN_NOTHING_STAGED}</strong>
        </p>
        <p className="muted">{ALAN_NOTHING_STAGED_DETAIL}</p>
        <Link className="btn btn-ghost" to="/approvals">
          Open approvals
        </Link>
      </article>
    </section>
  );
}
