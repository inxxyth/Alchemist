// The plugin shell shared by `/plugin` (embedded) and `/chat` (standalone).
//
// Tabs, copy and geometry come from `lib/plugin.ts` so the vitest suite pins
// them. Nothing here fetches: the Day 1 gate is that the shell renders with an
// empty state and no existing route breaks. The Alan tab is deliberately a
// seam — thread list, transcript and evidence land with the Day 2 chat spine.

import { useState } from "react";
import { Link } from "react-router-dom";
import {
  ALAN_COMPOSER_SEAM,
  ALAN_GUARDRAIL,
  ALAN_VOICE_SEAM,
  DEFAULT_TAB,
  WORKBENCH_LINKS,
  tabsFor,
  type PluginTabId,
  type PluginVariant,
} from "../../lib/plugin";
import { EmptyState } from "../Ui";
import { MicButton } from "./MicButton";
import { Overview } from "./Overview";

function AlanPanel() {
  return (
    <div className="alan-chat-panel">
      <div className="grid-2">
        <div className="card alan-card">
          <h2>Conversations</h2>
          <EmptyState
            title="No conversations yet."
            detail="The chat spine arrives on Day 2."
          />
        </div>
        <div className="card alan-card">
          <h2>Evidence</h2>
          <p className="muted">
            Every answer will carry citation pills — clause, graph path, row count — or a
            typed refusal. Nothing is grounded yet.
          </p>
          <p className="muted">{ALAN_GUARDRAIL}</p>
        </div>
      </div>

      <div className="card alan-card alan-conversation">
        <EmptyState title="The conversation is empty." detail={ALAN_COMPOSER_SEAM} />
        <div className="alan-composer" data-testid="alan-composer">
          <label className="alan-composer-label" htmlFor="alan-composer-input">
            Ask Alan
          </label>
          <textarea
            id="alan-composer-input"
            className="alan-composer-input"
            rows={3}
            placeholder="Type a question. Nothing is sent on Day 1."
          />
          <div className="alan-composer-actions">
            <MicButton />
            <button
              type="button"
              className="btn"
              disabled
              title="Sending arrives with the chat spine on Day 2."
            >
              Send · Day 2
            </button>
          </div>
          <p className="muted alan-composer-note">{ALAN_VOICE_SEAM}</p>
        </div>
      </div>
    </div>
  );
}

function Workbench() {
  return (
    <div className="grid-2 alan-workbench">
      {WORKBENCH_LINKS.map((link) => (
        <Link key={link.to} className="card alan-card alan-workbench-card" to={link.to}>
          <strong>{link.label}</strong>
          <span className="muted">{link.detail}</span>
        </Link>
      ))}
    </div>
  );
}

function panelFor(tab: PluginTabId) {
  switch (tab) {
    case "overview":
      return <Overview />;
    case "alan":
      return <AlanPanel />;
    case "workbench":
      return <Workbench />;
  }
}

export function PluginShell({ variant }: { variant: PluginVariant }) {
  const tabs = tabsFor(variant);
  const [active, setActive] = useState<PluginTabId>(DEFAULT_TAB);
  const activeTab = tabs.some((tab) => tab.id === active) ? active : DEFAULT_TAB;
  const testId = variant === "chat" ? "alan-chat" : "alan-plugin";

  return (
    <div className={`alan alan-shell alan-shell-${variant}`} data-testid={testId}>
      <header className="alan-header">
        <div>
          <h1>Alchemist · Alan</h1>
          <p className="muted">{ALAN_GUARDRAIL}</p>
        </div>
        <span className="alan-badge" aria-label="Human approval required">
          Human approval required
        </span>
      </header>

      <div className="alan-tabs" role="tablist" aria-label="Alan sections">
        {tabs.map((tab) => (
          <button
            key={tab.id}
            type="button"
            role="tab"
            id={`alan-tab-${variant}-${tab.id}`}
            aria-selected={activeTab === tab.id}
            aria-controls={`alan-panel-${variant}-${tab.id}`}
            className={activeTab === tab.id ? "alan-tab active" : "alan-tab"}
            onClick={() => setActive(tab.id)}
          >
            {tab.label}
          </button>
        ))}
      </div>

      <div className="alan-panels">
        {tabs.map((tab) => (
          <section
            key={tab.id}
            role="tabpanel"
            id={`alan-panel-${variant}-${tab.id}`}
            aria-labelledby={`alan-tab-${variant}-${tab.id}`}
            hidden={activeTab !== tab.id}
            className="alan-tabpanel"
          >
            {panelFor(tab.id)}
          </section>
        ))}
      </div>
    </div>
  );
}
