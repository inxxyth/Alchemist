// Day 18: the read-only host/integration card (PLAN §2.1, §3.4, §11.2).
//
// It states what the school is connected to and how Alan decided the role.
// There is no connect, revoke, send, approve or execute control, and the card
// never renders a secret, a secret value, a token or a parent contact — the
// API does not send one.

import { api } from "../../api/client";
import type { HostIntegrationCard as HostCard } from "../../api/types";
import type { MessageKey } from "../../lib/branding";
import { useAsync } from "../../lib/useAsync";
import { useLocale } from "../LocaleProvider";
import { ErrorState, Loading, StatusBadge } from "../Ui";

const ROLE_SOURCE_KEYS: Record<string, MessageKey> = {
  host: "hostRoleSourceHost",
  session: "hostRoleSourceSession",
  default: "hostRoleSourceDefault",
};

const FALLBACK_KEYS: Record<string, MessageKey> = {
  extension: "hostFallbackExtension",
  none: "hostFallbackNone",
};

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="alan-host-row">
      <dt>{label}</dt>
      <dd>{value}</dd>
    </div>
  );
}

export function HostIntegrationCard() {
  const { t } = useLocale();
  const state = useAsync<HostCard>(() => api.pluginHost(), []);

  if (state.loading) return <Loading label={t("loadingOverview")} />;
  if (state.error || !state.data) {
    return (
      <article className="card alan-card" data-testid="alan-host-card">
        <h2>{t("hostTitle")}</h2>
        <ErrorState error={state.error} onRetry={() => undefined} />
      </article>
    );
  }

  const data = state.data;
  const fixture = data.host_status === "FIXTURE";
  const roleSource =
    ROLE_SOURCE_KEYS[data.role_source] ?? "hostRoleSourceSession";
  const missing =
    data.missing_input_code === "REAL_HOST_PROFILE"
      ? t("hostMissingRealProfile")
      : data.missing_input ?? "";

  return (
    <article
      className="card alan-card alan-host-card"
      data-testid="alan-host-card"
      aria-labelledby="alan-host-title"
    >
      <div className="alan-case-head">
        <h2 id="alan-host-title">{t("hostTitle")}</h2>
        <StatusBadge tone={fixture ? "warning" : "good"}>
          {fixture ? t("hostStatusFixture") : t("hostStatusConfigured")}
        </StatusBadge>
      </div>
      <p className="muted">{t("hostDetail")}</p>

      <dl className="alan-host-grid">
        <Row label={t("hostAdapter")} value={data.adapter} />
        <Row label={t("hostName")} value={data.display_name} />
        <Row label={t("hostRoleSource")} value={t(roleSource)} />
        <Row
          label={t("hostHostRole")}
          value={data.host_role || "—"}
        />
        <Row
          label={t("hostMappedRole")}
          value={data.mapped_role || "—"}
        />
        <Row label={t("hostEmbed")} value={data.embed_url} />
        <Row
          label={t("hostAncestors")}
          value={
            data.frame_ancestors.length > 0
              ? data.frame_ancestors.join(" · ")
              : t("hostNoOrigins")
          }
        />
        <Row
          label={t("hostFallback")}
          value={t(FALLBACK_KEYS[data.fallback] ?? "hostFallbackNone")}
        />
      </dl>

      {!data.role_mapped ? (
        <p className="alan-host-unmapped" data-testid="alan-host-unmapped">
          {t("hostRoleUnmapped")}
        </p>
      ) : null}

      {fixture && missing ? (
        <p className="muted" data-testid="alan-host-missing">
          <strong>{t("hostMissing")}: </strong>
          {missing}
        </p>
      ) : null}

      <p className="muted">{t("hostReadOnly")}</p>
    </article>
  );
}
